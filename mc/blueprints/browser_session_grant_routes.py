"""Dashboard-only approval and revocation for individual browser chats."""
from flask import Blueprint, jsonify, request

from mc import browser_agent_read, browser_operate, browser_operate_auth, browser_session_grant as grants
from mc.blueprints import browser_routes as br
from mc.browser_route_access import dashboard_only
from mc.human_only_gate import refuse_non_human

bp = Blueprint('browser_session_grant_routes', __name__)
_URL = '/api/browser/profiles/<name>/session-grants'


def _proof_data():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@bp.post(_URL + '/list')
@dashboard_only('list browser chat grants')
def list_grants(name):
    if refused := refuse_non_human('list browser chat grants'):
        return refused
    proof = browser_operate_auth.snapshot()
    if refused := browser_operate_auth.require(_proof_data()):
        return refused
    with browser_operate.lock:
        if not browser_operate_auth.proof_current(proof):
            return jsonify(error='bad_passcode'), 403
        response = jsonify(grants=grants.list_live(name.strip().lower()), chats=grants.chat_metadata())
        response.cache_control.no_store = True
        return response


@bp.post(_URL)
@dashboard_only('allow a chat to operate the browser')
def create_grant(name):
    if refused := refuse_non_human('allow a chat to operate the browser'):
        return refused
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error='send a JSON object'), 400
    sid = data.get('agent_session_id')
    try:
        profile, _, _ = browser_agent_read.validate_policy(name, False, [])
        grants.validate_hosts(data.get('hosts'))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    proof = browser_operate_auth.snapshot()
    if refused := browser_operate_auth.require(data):
        return refused
    with browser_operate.lock:
        if not browser_operate_auth.proof_current(proof):
            return jsonify(error='bad_passcode'), 403
        if not isinstance(sid, str) or not grants.eligible(sid):
            return jsonify(error='Choose a manual chat.'), 403
        if not br.named_profile_exists(profile):
            return jsonify(error='The saved browser profile was not found.'), 404
        try:
            grant = grants.issue(sid, profile, data['hosts'])
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
    br._log(f'[browser] grant=session owner={sid} profile={profile} outcome=issued', flush=True)
    return jsonify(ok=True, grant=grant.metadata()), 201


@bp.delete(_URL + '/<agent_session_id>')
@dashboard_only('revoke browser chat access')
def delete_grant(name, agent_session_id):
    if refused := refuse_non_human('revoke browser chat access'):
        return refused
    proof = browser_operate_auth.snapshot()
    if refused := browser_operate_auth.require(_proof_data()):
        return refused
    with browser_operate.lock:
        if not browser_operate_auth.proof_current(proof):
            return jsonify(error='bad_passcode'), 403
        revoked = grants.revoke(agent_session_id, name.strip().lower())
    if revoked:
        br._log(f'[browser] grant=session owner={agent_session_id} profile={name} outcome=revoked',
                flush=True)
    return jsonify(ok=True)
