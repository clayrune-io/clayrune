"""The Desk conversation read as a POST, for the page.

The Android app re-issues every GET natively and forwards neither `Origin` nor
`Sec-Fetch-Site`, so `refuse_non_human_reader` takes a person on the phone for
an agent. A POST from the app carries `Origin`, which `refuse_non_human` reads.
Same answer as the GET; writes nothing.
"""
from typing import Callable

from flask import Blueprint, jsonify

from mc import desk_agent_chat
from mc.blueprints import desk_routes
from mc.desk_pieces import PieceError
from mc.human_only_gate import refuse_non_human


def register(bp: Blueprint, fail: Callable) -> None:
    @bp.post('/api/desk/projects/<project_id>/chat/read')
    def read_agent_chat(project_id: str):
        refusal = refuse_non_human('read the Desk conversation')
        if refusal is not None:
            return refusal
        try:
            response = jsonify(desk_agent_chat.read(project_id, desk_routes.load_project))
            response.cache_control.no_store = True
            return response
        except PieceError as exc:
            return fail(exc)
