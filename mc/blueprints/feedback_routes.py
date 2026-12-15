"""Expose the feedback Worker URL and the modal's editable version/OS prefill."""
from __future__ import annotations

import platform

from flask import Blueprint, jsonify

from mc import state
from mc.backup import _clayrune_version

bp = Blueprint('feedback_routes', __name__)
DEFAULT_WORKER_URL = 'https://feedback.clayrune.io/v1/feedback'


def _os_label() -> str:
    return f"{platform.system()} {platform.release()}".strip() or 'unknown OS'


@bp.route('/api/feedback/context')
def feedback_context():
    """The browser submits feedback directly to the Worker or a mail app."""
    worker_url = state.CONFIG.get('feedback_worker_url', DEFAULT_WORKER_URL)
    return jsonify({
        'version': _clayrune_version(),
        'os': _os_label(),
        'worker_url': worker_url if isinstance(worker_url, str) else '',
    })
