"""Take back one thing the Desk agent did: a person's click, never the agent's."""
from typing import Callable

from flask import Blueprint, jsonify, request

from mc.blueprints import desk_routes
from mc.desk_agent_act import undo_turn
from mc.desk_pieces import PieceError
from mc.human_only_gate import refuse_non_human


def register(bp: Blueprint, fail: Callable) -> None:
    @bp.post('/api/desk/projects/<project_id>/chat/<turn_id>/acts/<act_id>/undo')
    def post_agent_act_undo(project_id: str, turn_id: str, act_id: str):
        refusal = refuse_non_human('undo something the Desk agent did')
        if refusal is not None:
            return refusal
        try:
            return jsonify(undo_turn.run(project_id, turn_id, act_id, request.get_json(silent=True),
                                         desk_routes.load_project))
        except PieceError as exc:
            return fail(exc)
