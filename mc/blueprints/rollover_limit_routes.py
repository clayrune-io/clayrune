"""GET the facts Settings needs to check per-character rollover limits (MC-1178).

Read-only. The limits themselves are saved through PUT /api/config and its
passcode gate; there is deliberately no write route here.
"""
from flask import Blueprint, jsonify

from mc import midturn_rollover
from mc.rollover_floor_report import recent_floors
from mc.rollover_threshold import MIN_THRESHOLD

bp = Blueprint('rollover_limits', __name__)


@bp.get('/api/rollover/character-floors')
def character_floors():
    # The writer's own directory resolution, so reader and writer cannot drift.
    response = jsonify(min_threshold=MIN_THRESHOLD,
                       floors=recent_floors(midturn_rollover._log_dir()))
    response.headers['Cache-Control'] = 'no-store'
    return response
