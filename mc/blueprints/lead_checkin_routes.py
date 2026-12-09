"""Profile capability preview and evidence that the dashboard opened the lead chat."""
from __future__ import annotations

from dataclasses import asdict
import time
from typing import Any

from flask import Blueprint, jsonify, request

from mc import lead_checkin_settings, lead_conversation, project_ledger
from mc.human_only_gate import human_only
from mc.lead_checkin_store import Checkins

bp = Blueprint('lead_checkin', __name__)


def _lead(project: dict[str, Any]) -> dict[str, Any]:
    from mc.blueprints import agent_routes as ar

    pid = project['id']
    path = lead_conversation.link_path(ar.DATA_DIR, pid)
    active = [row for row in ar.agent_sessions.copy().values() if row.get('project_id') == pid]
    _, row = lead_conversation.select(path, project, active + ar._load_agent_log(pid, strict=True))
    return row or {}


@bp.get('/api/project/<project_id>/lead-checkin')
def capability(project_id: str):
    from mc.blueprints import agent_routes as ar

    project = ar.load_project(project_id)
    if not project:
        return jsonify(error='Project not found'), 404
    selected = request.args.get('character', project.get('default_character') or '')
    candidate = dict(project, default_character=selected)
    row = _lead(candidate) if selected and selected == project.get('default_character') else {}
    return jsonify(asdict(lead_checkin_settings.capability(candidate, row.get('provider') or '')))


@bp.post('/api/project/<project_id>/lead-checkin/viewed')
@human_only('mark a project lead conversation viewed')
def viewed(project_id: str):
    from mc.blueprints import agent_routes as ar

    opened_at = time.time()
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get('session_id'), str):
        return jsonify(error='session_id required'), 400
    rendered_through = project_ledger.epoch(data.get('rendered_through'))
    project = ar.load_project(project_id)
    if project and project.get('checkin_enabled') is True and project.get('default_character'):
        row = _lead(project)
        if row and data['session_id'] == row.get('session_id') and rendered_through > 0:
            Checkins(ar.DATA_DIR, project_id).seen(data['session_id'], min(rendered_through, opened_at))
    return '', 204
