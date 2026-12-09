"""Read-only project ledger endpoint."""
from __future__ import annotations

from flask import Blueprint, jsonify
import sqlite3

from mc.blueprints import agent_routes, project_routes
from mc.core import _log
from mc.project_ledger_view import current_ledger

bp = Blueprint('project_ledger_routes', __name__)


@bp.get('/api/project/<project_id>/ledger')
def get_ledger(project_id: str):
    project = project_routes.load_project(project_id)
    if project is None:
        return jsonify({'error': 'project not found'}), 404
    try:
        return jsonify(current_ledger(project_routes.DATA_DIR, project,
                                      agent_log=agent_routes._load_agent_log(project_id, strict=True)))
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log(f'[project-ledger] {project_id}: read failed ({type(exc).__name__}): {exc}', flush=True)
        return jsonify({'error': 'project ledger unavailable'}), 503
