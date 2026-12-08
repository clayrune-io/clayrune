"""Composer duplicate route: content only, never a release or approval."""
from flask import Blueprint, jsonify, request

from mc import desk_piece_duplicate, desk_pieces

bp = Blueprint('desk_piece_duplicate_routes', __name__)
_FIELDS = ('id', 'campaign_id', 'version_id', 'scheduled_at', 'planned_at')


@bp.post('/api/desk/pieces/<piece_id>/duplicate')
def duplicate_post(piece_id: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or any(k not in _FIELDS for k in data):
        return jsonify({'error': f'body must be an object containing only {", ".join(_FIELDS)}'}), 400
    try:
        campaign_id = data.get('campaign_id')
        result = desk_piece_duplicate.duplicate_post(
            piece_id, campaign_id, new_id=data.get('id'),
            without_campaign='campaign_id' in data and campaign_id is None,
            version_id=data.get('version_id'), scheduled_at=data.get('scheduled_at'),
            planned_at=data.get('planned_at'),
        )
        return jsonify(result), 201
    except desk_pieces.PieceError as exc:
        return jsonify({'error': str(exc)}), exc.status


@bp.delete('/api/desk/pieces/<piece_id>/duplicate')
def discard_copy(piece_id: str):
    try:
        desk_piece_duplicate.discard_copy(piece_id)
        return jsonify({'ok': True})
    except desk_pieces.PieceError as exc:
        return jsonify({'error': str(exc)}), exc.status
