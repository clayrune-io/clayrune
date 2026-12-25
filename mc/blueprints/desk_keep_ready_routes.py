"""The switch "Keep 7 days of posts ready" (MC-1301 unit 4).

GET reads the campaign screen's line. POST saves the person's choice: an agent or
an unattended caller is refused outright, and turning it on or raising the weekly
run limit also needs the dashboard passcode (the check the campaign's approval
uses). Turning it off or lowering the limit does not.
"""
from flask import Blueprint, jsonify, request

from mc import desk_keep_ready as keep_ready
from mc.blueprints.secrets_routes import _require_human_passcode
from mc.human_only_gate import human_only

bp = Blueprint('desk_keep_ready_routes', __name__)
_PATH = '/api/desk/campaigns/<campaign_id>/keep-ready'


def _project(project_id):
    from mc.blueprints import desk_routes   # lazy: desk_routes registers this blueprint
    return desk_routes.load_project(project_id) if (desk_routes.load_project and project_id) else None


def _status(campaign_id):
    out = keep_ready.status(campaign_id, camp_project=_project)
    if out is None:
        return jsonify({'error': 'campaign not found'}), 404
    return jsonify(out)


@bp.get(_PATH)
def read(campaign_id):
    return _status(campaign_id)


@bp.post(_PATH)
@human_only('set drafting ahead on a campaign')
def save(campaign_id):
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    try:
        enabled, limit = keep_ready.parse_settings(data)
    except ValueError as err:
        return jsonify({'error': str(err)}), 400
    camp = keep_ready.campaign_record(campaign_id)
    if camp is None:
        return jsonify({'error': 'campaign not found'}), 404
    checked = False
    if keep_ready.is_raise(camp, enabled, limit):
        refused = _require_human_passcode(data)
        if refused is not None:
            return refused
        checked = True
    try:
        saved = keep_ready.set_settings(campaign_id, enabled, limit, raising_allowed=checked)
    except PermissionError as err:   # it changed between the check and the save
        return jsonify({'error': str(err)}), 409
    if saved is None:
        return jsonify({'error': 'campaign not found'}), 404
    return _status(campaign_id)
