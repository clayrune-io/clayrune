"""Free model suggestions for a storyboard (MC-1304). Nothing is generated or spent."""
from __future__ import annotations

from flask import Blueprint, request

from mc import desk_engines as engines
from mc import desk_model_suggest as suggest
from mc.blueprints.desk_model_discovery_routes import _call
from mc.unattended import is_unattended_caller

bp = Blueprint('desk_model_suggest', __name__)


def _run(engine_id: str, step):
    def run():
        if engine_id != suggest.ENGINE_ID:
            raise engines.Refused('unknown_engine', 'Only Higgsfield (sign in) models can be suggested', 400)
        return step(request.get_json(silent=True), unattended=is_unattended_caller())
    return _call(run)


@bp.post('/api/desk/engines/<engine_id>/models/suggest')
def suggest_models(engine_id: str):
    return _run(engine_id, suggest.shortlist)


@bp.post('/api/desk/engines/<engine_id>/models/suggest/price')
def suggest_price(engine_id: str):
    return _run(engine_id, suggest.price_one)
