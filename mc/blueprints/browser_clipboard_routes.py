"""`/api/browser/clipboard`: the clicking viewer fetches what the page copied.

The rules live in mc/browser_pane_clipboard.py. This route only checks the
caller is a person at the dashboard holding the token their own click returned.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import browser_pane_clipboard
from mc.browser_route_access import dashboard_only, dashboard_unresolved
from mc.state import browser_sessions

bp = Blueprint('browser_clipboard_routes', __name__)


@bp.route('/api/browser/clipboard', methods=['POST'])
@dashboard_only('receive text copied in the browser dashboard')
def browser_clipboard():
    data = request.get_json(silent=True) or {}
    session = browser_sessions.get(data.get('session_id'))
    if not session or session['status'] != 'running':
        return jsonify({'error': 'unknown or stopped session'}), 404
    if dashboard_unresolved():
        return jsonify({'done': True})
    token = data.get('token')
    response = jsonify(browser_pane_clipboard.collect(session, token if isinstance(token, str) else ''))
    response.headers['Cache-Control'] = 'no-store'
    return response
