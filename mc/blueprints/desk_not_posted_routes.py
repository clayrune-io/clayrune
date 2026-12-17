"""Passcode-gated release of a Desk spend hold after checking the account."""
from flask import Blueprint, request

from mc import desk_not_posted
from mc.blueprints.desk_routes import _human_only, _piece_call

bp = Blueprint('desk_not_posted_routes', __name__)


@bp.post('/api/desk/pieces/<piece_id>/versions/<version_id>/not-posted')
def not_posted(piece_id: str, version_id: str):
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    refused = _human_only('mark as not posted', data, 'a version')
    if refused:
        return refused
    return _piece_call(desk_not_posted.resolve, piece_id, version_id, data.get('reason'))
