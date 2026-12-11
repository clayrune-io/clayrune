"""The Desk bar's project-scoped conversation routes."""
from flask import Blueprint, jsonify, request

from mc import desk_agent_chat, desk_dispatch
from mc.blueprints import desk_agent_act_undo_routes, desk_agent_chat_read_routes, desk_agent_turn_outcome_routes, desk_routes
from mc.desk_pieces import PieceError
from mc.human_only_gate import refuse_non_human_reader

bp = Blueprint('desk_agent_chat', __name__)


def _fail(exc: PieceError):
    body: dict = {'error': str(exc)}
    if exc.problems:
        body['problems'] = exc.problems
    return jsonify(body), exc.status


desk_agent_chat_read_routes.register(bp, _fail)
desk_agent_turn_outcome_routes.register(bp, _fail)
desk_agent_act_undo_routes.register(bp, _fail)


@bp.get('/api/desk/projects/<project_id>/chat')
def get_agent_chat(project_id: str):
    refusal = refuse_non_human_reader('read the Desk conversation')
    if refusal is not None:
        return refusal
    try:
        response = jsonify(desk_agent_chat.read(project_id, desk_routes.load_project))
        response.cache_control.no_store = True
        return response
    except PieceError as exc:
        return _fail(exc)


@bp.post('/api/desk/projects/<project_id>/chat')
def post_agent_chat(project_id: str):
    refusal = desk_dispatch.chat_caller_refusal()
    if refusal is not None:
        return jsonify({'error': refusal}), 403
    try:
        return jsonify(desk_agent_chat.chat(project_id, request.get_json(silent=True), desk_routes.load_project))
    except PieceError as exc:
        return _fail(exc)
