"""A persistent project lead chat and a single-flight New Chat entry point."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Callable
import uuid

from flask import jsonify, make_response, request

from mc import off_record, project_ledger
from mc.atomic_json import write_json_atomic
from mc.core import _log
from mc.project_ledger_context import is_lead_character


_locks: dict[Path, Any] = {}
_locks_guard = threading.Lock()
REOPENING = 'clayrune.reopening_lead_conversation'


def open_or_continue(project_dir: Path, project: dict[str, Any], character: dict[str, Any] | None,
                     *, load_rows: Callable[[], list[dict[str, Any]]],
                     live_rows: Callable[[], list[dict[str, Any]]],
                     start: Callable[[str], str], send: Callable[[str], Any]) -> Any:
    """Adopt the newest eligible chat once. Otherwise reserve the fresh id before spawning."""
    path = project_ledger.Ledger(project_dir, project['id']).path.with_suffix('.lead.json')
    with _locks_guard:
        lock = _locks.setdefault(path, threading.Lock())
    with lock:
        try:
            selected = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            selected = {}
        if not isinstance(selected, dict):
            raise ValueError('project lead conversation record is invalid')
        if not is_lead_character(project, character):
            return start('')
        registry = off_record.snapshot()
        if registry is None:
            return jsonify(ok=False, error='Conversation privacy registry unavailable'), 503
        rows = live_rows() + load_rows()
        hidden = {row.get('session_id') for row in rows if off_record.is_off_record(row, registry)}
        candidates = {}
        for row in rows:
            sid = row.get('session_id')
            if (sid and sid not in hidden and is_lead_character(project, row.get('character'))
                    and row.get('trigger_type') in (None, '', 'manual')
                    and row.get('source') != 'agent' and not row.get('housekeeping')
                    and not row.get('hivemind_ws_id') and not row.get('spawned_by_session_id')
                    and not row.get('_notify_session') and not row.get('_notify_workflow')
                    and (row.get('claude_session_id') or row.get('provider_session_id')
                         or row.get('proc') is not None or row.get('status') == 'running')):
                candidates.setdefault(sid, row)
        ref = project['default_character']
        linked = selected.get('session_id') if selected.get('character') == ref else None
        sid = linked if linked in candidates else max(
            candidates, key=lambda key: project_ledger.epoch(candidates[key].get('ts')
                                                             or candidates[key].get('started_at')), default='')
        existing = bool(sid)
        sid = sid or uuid.uuid4().hex[:12]
        if sid != linked:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(path, {'character': ref, 'session_id': sid})
        if not existing:
            return start(sid)
        response = make_response(send(sid))
        body = response.get_json(silent=True)
        if isinstance(body, dict) and body.get('ok') and body.get('session_id'):
            resumed = body['session_id']
            if resumed != sid:
                try:
                    write_json_atomic(path, {'character': ref, 'session_id': resumed})
                except OSError as exc:
                    _log(f"[lead-conversation] {project['id']}: resumed link write failed: {exc}")
            return jsonify({**body, 'reopened_lead': True}), response.status_code
        return response


def send_existing(project_id: str, session_id: str, data: dict[str, Any], task: str,
                  send: Callable[[str], Any]) -> Any:
    data.update(session_id=session_id, message=task)
    request.environ[REOPENING] = True
    return send(project_id)
