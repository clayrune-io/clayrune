"""The chat's model menu: what it can run on, and the person's pick.

A pick for another vendor is only stored here. `mc/chat_engine_switch.py`
applies it when the person sends their next message.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import chat_engine_switch as chat_engine
from mc import state
from mc.core import _log
from mc.human_only_gate import human_only

bp = Blueprint('chat_engine', __name__)


def _record(project_id: str, session_id: str) -> dict:
    live = state.agent_sessions.get(session_id)
    if live is not None:
        return live if live.get('project_id') == project_id else {}
    return chat_engine._row(project_id, session_id)


@bp.get('/api/project/<project_id>/agent/<session_id>/engine')
def engine_menu(project_id: str, session_id: str):
    record = _record(project_id, session_id)
    if not record:
        return jsonify(error='session not found'), 404
    current = chat_engine.vendor_of(record)
    fixed = chat_engine.chat_refusal(record)
    groups = chat_engine.menu(current)
    if fixed:
        groups = [group for group in groups if group['current']]
    return jsonify(provider=current, groups=groups, fixed=fixed,
                   pinned_model=record.get('pinned_model') or '',
                   **chat_engine.payload(record))


@bp.post('/api/project/<project_id>/agent/<session_id>/engine')
@human_only('switch a chat to another engine')
def engine_pick(project_id: str, session_id: str):
    try:
        choice = chat_engine.parse_choice(request.get_json(silent=True))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    record = _record(project_id, session_id)
    if not record:
        return jsonify(error='session not found'), 404
    current = chat_engine.vendor_of(record)
    try:
        if choice['provider'] != current:
            return jsonify(chat_engine.pick(project_id, session_id, choice))
        if refusal := chat_engine.model_refusal(current, choice['model']):
            return jsonify(error=refusal), 400
        if current == 'claude' and session_id in state.agent_sessions:
            from mc.blueprints import agent_routes as ar
            chat_engine.set_choice(project_id, session_id, None)
            return ar.agent_set_model(project_id, session_id)
        chat_engine.pin_model(project_id, session_id, choice['model'])
        return jsonify(ok=True, session_id=session_id, pinned_model=choice['model'], pending=True)
    except chat_engine.SwitchRefused as e:
        return jsonify(error=str(e)), 409
    except Exception as e:
        _log(f'[engine-switch] {project_id}/{session_id[:12]}: pick not saved: {e}', flush=True)
        return jsonify(error='Could not save the choice.'), 503
