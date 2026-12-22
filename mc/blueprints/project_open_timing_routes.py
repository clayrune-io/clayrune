"""Store bounded dashboard project-open samples under the installation data root."""

import json
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from typing import Any

from flask import Blueprint, jsonify, request

from mc import state
from mc.blueprints import remote_routes
from mc.core import _log

CONFIG_KEY = 'project_open_timing_enabled'
ENDPOINT = '/api/project-open-timing'
PER_DEVICE = 50
MAX_DEVICES = 32
MAX_RESOURCES = 256
MAX_BODY = 48 * 1024
DEVICE = re.compile(r'[a-f0-9]{32}')
PROJECT = re.compile(r'[\w.-]{1,128}')
VERSION = re.compile(r'[0-9][\w.+-]{0,39}', re.ASCII)
ROUTE = re.compile(r'/api/(?:project/:project(?:/(?:[a-z-]+(?:/(?:log|status))?|\*))?|[a-z-]+|\*)')
PROTOCOL = re.compile(r'[a-zA-Z0-9/._-]{0,24}')
FIELDS = {
    'device_id', 'project_id', 'opened_at_ms', 'viewport_width', 'apk_version',
    'body_ms', 'chat_list_ms', 'first_chat_row_ms', 'window_ms',
    'resources', 'resources_omitted',
}
# Sent together by current pages (MC-1263). A tab loaded before them posts FIELDS.
VIEW_FIELDS = {'chat_view_ms', 'list_mode'}
LIST_MODES = (None, 'chats', 'topics', 'channel')


def _matches(value: Any, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _integer(value: Any, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _resource(row: Any, window_ms: int) -> bool:
    if not isinstance(row, list) or len(row) != 6:
        return False
    route, start, ttfb, end, size, protocol = row
    return (
        isinstance(route, str) and len(route) <= 80 and _matches(route, ROUTE)
        and _integer(start, 0, window_ms) and _integer(end, start, window_ms)
        and (ttfb is None or _integer(ttfb, 0, end - start + 1))
        and _integer(size, 0, 2**53 - 1) and _matches(protocol, PROTOCOL)
    )


def _valid(sample: Any) -> bool:
    if not isinstance(sample, dict) or set(sample) not in (FIELDS, FIELDS | VIEW_FIELDS):
        return False
    window_ms = sample['window_ms']
    chat_view_ms = sample.get('chat_view_ms')
    return (
        _matches(sample['device_id'], DEVICE) and _matches(sample['project_id'], PROJECT)
        and _integer(sample['opened_at_ms'], 0, 2**53 - 1)
        and _integer(sample['viewport_width'], 0, 32_768)
        and sample.get('list_mode') in LIST_MODES
        and (sample['apk_version'] is None or _matches(sample['apk_version'], VERSION))
        and _integer(window_ms, 0, 30_000)
        and all(sample[key] is None or _integer(sample[key], 0, window_ms)
                for key in ('body_ms', 'chat_list_ms', 'first_chat_row_ms'))
        and (chat_view_ms is None or _integer(chat_view_ms, 0, window_ms))
        and _integer(sample['resources_omitted'], 0, 2**53 - 1)
        and isinstance(sample['resources'], list) and len(sample['resources']) <= MAX_RESOURCES
        and all(_resource(row, window_ms) for row in sample['resources'])
    )


def _device_label() -> str | None:
    if not remote_routes._is_cf_tunneled_request():
        return None
    nonce = remote_routes._cf_session_nonce_from_request()
    if not nonce:
        return None
    entry = remote_routes._load_session_labels().get(nonce)
    label = entry.get('label') if isinstance(entry, dict) else None
    return label[:80] if isinstance(label, str) and label else None


def create_blueprint(data_root: Path) -> Blueprint:
    bp = Blueprint('project_open_timing', __name__)
    store_path = data_root / 'diag' / 'project_open_timing.sqlite3'

    def connect() -> sqlite3.Connection:
        store_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(store_path)
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS opens (
                id INTEGER PRIMARY KEY, device TEXT NOT NULL,
                label TEXT, sample TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS opens_by_device ON opens (device, id)')
        except sqlite3.Error:
            db.close()
            raise
        return db

    @bp.post(ENDPOINT)
    def record():
        if state.CONFIG.get(CONFIG_KEY, True) is False:
            return '', 204
        if not request.is_json:
            return jsonify(error='expected application/json'), 415
        if request.content_length is not None and request.content_length > MAX_BODY:
            return jsonify(error='timing record too large'), 413
        raw = request.stream.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return jsonify(error='timing record too large'), 413
        try:
            sample = json.loads(raw)
        except (ValueError, RecursionError):
            return jsonify(error='invalid project-open timing record'), 400
        if not _valid(sample):
            return jsonify(error='invalid project-open timing record'), 400
        try:
            label = _device_label()
            device = sample['device_id']
            with closing(connect()) as db, db:
                inserted = db.execute(
                    'INSERT INTO opens (device, label, sample) VALUES (?, ?, ?)',
                    (device, label, json.dumps(sample, separators=(',', ':'))),
                )
                db.execute('''DELETE FROM opens WHERE id IN (
                    SELECT id FROM opens WHERE device = ? ORDER BY id DESC LIMIT -1 OFFSET ?
                )''', (device, PER_DEVICE))
                db.execute('''DELETE FROM opens WHERE device IN (
                    SELECT device FROM opens GROUP BY device ORDER BY max(id) DESC LIMIT -1 OFFSET ?
                )''', (MAX_DEVICES,))
        except (OSError, sqlite3.Error) as exc:
            _log(f'[project-open-timing] write failed: {exc}', level='error')
            return jsonify(error='timing store unavailable'), 503
        return jsonify(id=inserted.lastrowid), 201

    @bp.get(ENDPOINT)
    def read():
        device = request.args.get('device_id')
        label = request.args.get('device_label')
        if (device is not None and not _matches(device, DEVICE)
                or label is not None and len(label) > 80):
            return jsonify(error='invalid device filter'), 400
        try:
            limit = int(request.args.get('limit', PER_DEVICE))
            if not 1 <= limit <= MAX_DEVICES * PER_DEVICE:
                raise ValueError
        except ValueError:
            return jsonify(error=f'limit must be between 1 and {MAX_DEVICES * PER_DEVICE}'), 400
        rows = []
        try:
            if store_path.exists():
                with closing(connect()) as db:
                    rows = db.execute('''SELECT id, label, sample FROM opens
                        WHERE (? IS NULL OR device = ?) AND (? IS NULL OR label = ?)
                        ORDER BY id DESC LIMIT ?''', (device, device, label, label, limit)).fetchall()
            records = [dict(json.loads(sample), id=index, device_label=device_label)
                       for index, device_label, sample in rows]
        except (OSError, sqlite3.Error, ValueError) as exc:
            _log(f'[project-open-timing] read failed: {exc}', level='error')
            return jsonify(error='timing store unavailable'), 503
        response = jsonify(enabled=state.CONFIG.get(CONFIG_KEY, True) is not False, records=records)
        response.headers['Cache-Control'] = 'no-store'
        return response

    return bp
