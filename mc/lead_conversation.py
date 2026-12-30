"""A persistent project lead chat and a single-flight New Chat entry point."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Callable
import uuid

from flask import jsonify, make_response, request

from mc import off_record, project_ledger
from mc.identity import resolve_identity
from mc.atomic_json import write_json_atomic
from mc.core import _log
from mc.project_ledger_context import is_lead_character


_locks: dict[Path, Any] = {}
_locks_guard = threading.Lock()
REOPENING = 'clayrune.reopening_lead_conversation'
CHECKIN_TRIGGER = 'project-lead-checkin'
THREAD_TRIGGER = 'conversation-thread'


def is_checkin(row: dict[str, Any]) -> bool:
    return row.get('trigger_type') == 'schedule' and row.get('trigger_id') == CHECKIN_TRIGGER


def link_path(project_dir: Path, project_id: str) -> Path:
    return project_ledger.Ledger(project_dir, project_id).path.with_suffix('.lead.json')


def link_lock(path: Path) -> Any:
    with _locks_guard:
        return _locks.setdefault(path, threading.RLock())


def _read_link(path: Path) -> dict:
    try:
        selected = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        selected = {}
    if not isinstance(selected, dict):
        raise ValueError('project lead conversation record is invalid')
    return selected


def select(path: Path, project: dict[str, Any], rows: list[dict[str, Any]], *,
           agent: str | None = None, registry=off_record._UNSET) -> tuple[str, dict[str, Any] | None]:
    selected = _read_link(path)
    if registry is off_record._UNSET:
        registry = off_record.snapshot()
    if registry is None:
        raise OSError('Conversation privacy registry unavailable')
    hidden = {row.get('session_id') for row in rows if off_record.is_off_record(row, registry)}
    candidates: dict[str, dict[str, Any]] = {}
    for row in rows:
        sid = row.get('session_id')
        character = row.get('character')
        matching = (is_lead_character(project, character) if agent is None else
                    resolve_identity(character, row.get('source') or '')['key'] == agent)
        if (sid and sid not in hidden and matching
                and row.get('trigger_id') != THREAD_TRIGGER
                and (row.get('trigger_type') in (None, '', 'manual') or is_checkin(row))
                and row.get('source') != 'agent' and not row.get('housekeeping')
                and (agent is None or row.get('source') != 'split-send')
                and not row.get('hivemind_ws_id') and not row.get('spawned_by_session_id')
                and not row.get('_notify_session') and not row.get('_notify_workflow')
                and (row.get('claude_session_id') or row.get('provider_session_id')
                     or row.get('proc') is not None or row.get('status') == 'running')):
            candidates.setdefault(sid, row)
    ref = project.get('default_character')
    links = selected.get('agents') or {}
    if not isinstance(links, dict):
        raise ValueError('project agent conversation links are invalid')
    if agent is None or agent == ref:
        linked = selected.get('session_id') if selected.get('character') == ref else ''
        if agent is not None and not linked:
            linked = links.get(agent, '')
    else:
        linked = links.get(agent, '')
    sid = linked if linked in candidates else max(
        candidates, key=lambda key: project_ledger.epoch(candidates[key].get('ts')
                                                         or candidates[key].get('started_at')), default='')
    return linked or '', candidates.get(sid)


def save_link(path: Path, project: dict[str, Any], sid: str, *, agent: str | None = None) -> None:
    with link_lock(path):
        selected = _read_link(path)
        ref = project.get('default_character')
        if agent is None or agent == ref:
            previous = selected.get('character')
            if previous and previous != ref and selected.get('session_id'):
                selected.setdefault('agents', {})[previous] = selected['session_id']
            selected.update(character=ref, session_id=sid)
        else:
            selected.setdefault('agents', {})[agent] = sid
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, selected)


def open_or_continue(project_dir: Path, project: dict[str, Any], character: dict[str, Any] | None,
                     *, load_rows: Callable[[], list[dict[str, Any]]],
                     live_rows: Callable[[], list[dict[str, Any]]],
                     start: Callable[[str], str], send: Callable[[str], Any]) -> Any:
    """Adopt the newest eligible chat once. Otherwise reserve the fresh id before spawning."""
    path = link_path(project_dir, project['id'])
    with link_lock(path):
        if not is_lead_character(project, character):
            return start('')
        try:
            linked, row = select(path, project, live_rows() + load_rows())
        except OSError:
            return jsonify(ok=False, error='Conversation privacy registry unavailable'), 503
        sid = row['session_id'] if row else ''
        existing = bool(sid)
        sid = sid or uuid.uuid4().hex[:12]
        if sid != linked:
            save_link(path, project, sid)
        if not existing:
            return start(sid)
        response = make_response(send(sid))
        body = response.get_json(silent=True)
        if isinstance(body, dict) and body.get('ok') and body.get('session_id'):
            resumed = body['session_id']
            if resumed != sid:
                try:
                    save_link(path, project, resumed)
                except OSError as exc:
                    _log(f"[lead-conversation] {project['id']}: resumed link write failed: {exc}")
            return jsonify({**body, 'reopened_lead': True}), response.status_code
        return response


def send_existing(project_id: str, session_id: str, data: dict[str, Any], task: str,
                  send: Callable[[str], Any]) -> Any:
    data.update(session_id=session_id, message=task)
    request.environ[REOPENING] = True
    return send(project_id)
