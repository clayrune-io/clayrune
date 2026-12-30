"""Display projections of agent history after caller-specific redaction."""

import gzip
from typing import Any

from flask import Response, jsonify, request

from mc.agent_runtime import conversation_label_text
from mc.core import time_ago


_LIST_FIELDS = (
    'session_id', 'claude_session_id', 'provider_session_id', 'provider',
    'status', 'ts', 'ts_relative', 'num_turns', 'trigger_type', 'human_joined',
    'source', 'billing', 'spawned_by_session_id', 'rolled_into', 'synthesized',
    'hivemind_ws_id', 'plan_file', 'incognito', 'off_record', 'redacted',
)
_CHARACTER_FIELDS = ('name', 'scope', 'agent_name', 'display_name', 'avatar', 'deleted')
_IDENTITY_FIELDS = ('key', 'name', 'avatar')
_COMPLETED_FIELDS = (
    'session_id', 'claude_session_id', 'provider_session_id', 'provider',
    'status', 'num_turns', 'cost_usd', 'ts', 'started_at', 'ts_relative',
    'started_relative', 'summary',
)
_USAGE_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_input_tokens')
_PREVIEW_CHARS = 90
_COMPLETED_TASK_CHARS = 100
_LIST_DEFAULTS = {'provider': 'claude', 'billing': 'subscription'}


def _pick(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {key: row[key] for key in fields if key in row}


def list_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep resume, lineage and attribution metadata with bounded labels."""
    result = []
    for row in rows:
        item = {
            key: row[key] for key in _LIST_FIELDS
            if row.get(key) and row[key] != _LIST_DEFAULTS.get(key)
        }
        if not row.get('ts') and row.get('started_at'):
            item['started_at'] = row['started_at']
        for key, fields in (('character', _CHARACTER_FIELDS), ('identity', _IDENTITY_FIELDS)):
            value = row.get(key)
            if isinstance(value, dict) and value:
                item[key] = _pick(value, fields)
        task = row.get('task') or ''
        if task:
            item['task'] = task[:_PREVIEW_CHARS]
        # A present empty label suppressed the raw task fallback even before
        # projection. Strip injected blocks before clipping a fallback label.
        for key in ('first_user', 'last_user'):
            if key in row:
                label = conversation_label_text(row[key])[:_PREVIEW_CHARS]
                # The rail falls back to the task when a label is absent.
                if not label or label != item.get('task'):
                    item[key] = label
        if 'first_user' not in row and task:
            label = conversation_label_text(task, clipped=bool(row.get('synthesized')) and len(task) == 300)
            if label != task:
                item['first_user'] = label[:_PREVIEW_CHARS]
                if 'last_user' not in row:
                    item['last_user'] = item['first_user']
        result.append(item)
    return result


def list_response(rows: list[dict[str, Any]]) -> Response:
    response = jsonify(list_rows(rows))
    response.vary.add('Accept-Encoding')
    response.cache_control.no_store = True
    body = response.get_data()
    if request.accept_encodings['gzip'] > 0 and len(body) >= 1024:
        response.set_data(gzip.compress(body, compresslevel=1, mtime=0))
        response.headers['Content-Encoding'] = 'gzip'
    return response


def completed_page(rows: list[dict[str, Any]], limit: int) -> dict[str, Any]:
    """Full summaries and the usage counters required by the Agent Log tab."""
    eligible = [row for row in rows if not row.get('hivemind_ws_id')]
    items = []
    for row in eligible[:limit]:
        item = _pick(row, _COMPLETED_FIELDS)
        item['task'] = (row.get('task') or '')[:_COMPLETED_TASK_CHARS]
        item['ts_relative'] = time_ago(row.get('ts'))
        item['started_relative'] = time_ago(row.get('started_at'))
        usage = row.get('usage')
        if isinstance(usage, dict):
            item['usage'] = _pick(usage, _USAGE_FIELDS)
        items.append(item)
    return {'entries': items, 'total': len(eligible)}
