"""Desk release settings, preview and live queue reads."""
from flask import Blueprint, jsonify, request

from mc import desk, desk_autopilot, desk_autopilot_preview
from mc.blueprints.secrets_routes import _require_human_passcode
from mc.human_only_gate import human_only

bp = Blueprint('desk_autopilot_routes', __name__)


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _call(fn, campaign_id, *args, campaign=False):
    try:
        out = fn(campaign_id, *args)
    except desk.ApprovalRefused as err:
        return jsonify({'error': str(err), 'problems': err.problems}), 409
    except ValueError as err:
        return jsonify({'error': str(err)}), 400
    if out is None:
        return jsonify({'error': 'campaign not found'}), 404
    return jsonify(desk.v1_campaign(out) if campaign else out)


@bp.post('/api/desk/campaigns/<campaign_id>/autopilot/preview')
def preview(campaign_id):
    return _call(desk_autopilot_preview.preview, campaign_id, _body())


@bp.post('/api/desk/campaigns/<campaign_id>/autopilot/activate')
@human_only('activate Desk Autopilot')
def activate(campaign_id):
    data = _body()
    refused = _require_human_passcode(data)
    if refused is not None:
        return refused
    return _call(desk_autopilot.activate, campaign_id, data, campaign=True)


@bp.post('/api/desk/campaigns/<campaign_id>/autopilot/off')
@human_only('turn off Desk Autopilot')
def turn_off(campaign_id):
    return _call(desk_autopilot.turn_off, campaign_id, campaign=True)


@bp.get('/api/desk/review')
def review():
    return jsonify(desk_autopilot_preview.review(campaign_id=request.args.get('campaign_id') or None))
