"""GET /api/background-jobs: the rows of mc/job_view.py (MC-1236).

One in-memory read for the whole dashboard: the chat strip, the Floor figures
and the project tiles all draw from this answer.
"""
from flask import Blueprint, jsonify

from mc import job_view, state

bp = Blueprint('job_view_routes', __name__)


@bp.route('/api/background-jobs')
def background_jobs():
    return jsonify(job_view.view(dict(state.agent_sessions)))
