"""GET/PUT /api/project/<pid>/agent/<sid>/plan -- a session's plan record (MC-1174).

The record is what the turn-end stall guard reads (mc/plan_record.py). Who may
touch it is the server's call, from the same OS-level attribution
`/agent/dispatch` records as a spawner (`mc.dispatch_lineage`), never a body
field and never an Origin header an agent can forge:

  PUT  only the session itself. Anyone else, a person at the dashboard included,
       and any caller the OS cannot tie to a session, gets 403.
  GET  the session itself, or the dashboard (a browser Origin and no attribution
       to a managed agent) for any session. A bare curl nobody can attribute is
       refused: it cannot show the plan is its own.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

bp = Blueprint('plan_routes', __name__)


def _caller_sid() -> str:
    from mc import dispatch_lineage, state
    return dispatch_lineage.attributed_caller_session(
        request, state.agent_sessions, state.tracked_processes)


def _is_claimed() -> bool:
    """An agent's command with a broken parent chain: neither the session
    itself nor the dashboard."""
    from mc import caller_attribution, state
    return caller_attribution.request_attribution(
        request, state.agent_sessions, state.tracked_processes).status == caller_attribution.CLAIMED


def _refuse(what: str):
    return jsonify({'error': f'{what}: a session may write only its own plan record, '
                             'and the server decides which session is calling'}), 403


@bp.route('/api/project/<project_id>/agent/<session_id>/plan', methods=['GET'])
def get_plan(project_id, session_id):
    from mc import plan_record
    caller = _caller_sid()
    if caller:
        if caller != session_id:
            return _refuse("another session's plan is not readable by an agent")
    elif not request.headers.get('Origin') or _is_claimed():
        return _refuse('an unattributed caller cannot show the plan is its own')
    try:
        plan = plan_record.read(session_id)
    except ValueError:
        return jsonify({'error': 'invalid session id'}), 400
    return jsonify({'plan': plan, 'stalled': plan_record.is_stalled(session_id)})


@bp.route('/api/project/<project_id>/agent/<session_id>/plan', methods=['PUT'])
def put_plan(project_id, session_id):
    from mc import plan_record, state
    caller = _caller_sid()
    if not caller or caller != session_id:
        return _refuse('writing a plan record')
    session = state.agent_sessions.get(session_id)
    if not isinstance(session, dict) or session.get('project_id') != project_id:
        return jsonify({'error': 'session not found in this project'}), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON object body required: {"units": [...]}'}), 400
    plan, err = plan_record.write(session_id, project_id, data.get('units'))
    if plan is None:
        return jsonify({'error': err}), 400
    return jsonify({'ok': True, 'plan': plan, 'stalled': plan_record.is_stalled(session_id)})
