"""The page's report of what became of a change the Desk agent proposed."""
from typing import Callable

from flask import Blueprint, jsonify, request

from mc import desk_agent_turn_outcome
from mc.blueprints import desk_routes
from mc.desk_pieces import PieceError
from mc.human_only_gate import refuse_non_human


def register(bp: Blueprint, fail: Callable) -> None:
    @bp.post('/api/desk/projects/<project_id>/chat/outcome')
    def post_agent_turn_outcome(project_id: str):
        refusal = refuse_non_human('record what became of a Desk change')
        if refusal is not None:
            return refusal
        try:
            return jsonify(desk_agent_turn_outcome.report(
                project_id, request.get_json(silent=True), desk_routes.load_project))
        except PieceError as exc:
            return fail(exc)
