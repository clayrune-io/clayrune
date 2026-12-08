"""GET/PUT /api/project/<pid>/quick-replies (backlog bd2c43d4).

The global set is written through PUT /api/config like any other setting.
This route owns the project layer. Writing it is human-only: a chip is text a
person sends with one tap, so an agent must not be able to put words there.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import quick_replies, state
from mc.blueprints import project_routes
from mc.human_only_gate import human_only
from mc.project_mutate import mutate_project

bp = Blueprint('quick_replies', __name__)

_ROUTE = '/api/project/<project_id>/quick-replies'


@bp.route(_ROUTE)
def read(project_id):
    # A chat with no usable project record still gets the global chips.
    return jsonify(quick_replies.view(state.CONFIG, project_routes.load_project(project_id)))


@bp.route(_ROUTE, methods=['PUT'])
@human_only('edit quick replies')
def write(project_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'send a JSON object'}), 400
    changes = {}
    try:
        if 'project' in data:
            changes[quick_replies.PROJECT_KEY] = quick_replies.validate_list(data['project'], 'project')
        if 'hidden' in data:
            changes[quick_replies.HIDDEN_KEY] = quick_replies.validate_list(data['hidden'], 'hidden')
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    def apply(record):
        record.update(changes)
        return quick_replies.view(state.CONFIG, record)

    result = mutate_project(project_id, apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return jsonify(result)
