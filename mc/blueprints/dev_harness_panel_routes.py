"""Read routes for the basic harness panel (DH-M6). Neither one writes."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import dev_harness_panel as panel
from mc.blueprints import local_auth
from mc.dev_harness_catalogue import load_catalogue
from mc.dev_harness_native_plan import strict_loads
from mc.dev_harness_store import StoreError

bp = Blueprint('dev_harness_panel_routes', __name__)


def _chats(project_id: str) -> list[dict[str, str]]:
    """Open chats that can receive a background job's result."""
    from mc.blueprints import agent_routes
    rows = [s for s in list(agent_routes.agent_sessions.values())
            if s.get('project_id') == project_id and not s.get('incognito')
            and not s.get('_codex_unattended_sandbox')]
    rows.sort(key=lambda s: str(s.get('started_at') or ''), reverse=True)
    return [{'session_id': s['session_id'], 'title': str(s.get('task') or 'Chat')[:80]}
            for s in rows[:20]]


@bp.get('/api/project/<project_id>/dev-harness/overview')
def overview(project_id: str):
    from mc.blueprints.dev_harness_routes import _error, _project
    try:
        project, store = _project(project_id)
        value = panel.overview(store, project, load_catalogue())
        value['prerequisites']['passcode'] = local_auth._local_auth_is_configured()
        value['chats'] = _chats(project_id)
        return jsonify(value)
    except (ValueError, OSError, LookupError, StoreError) as exc:
        return _error(exc)


@bp.post('/api/project/<project_id>/dev-harness/review')
def review(project_id: str):
    from mc.blueprints.dev_harness_routes import _error, _project
    try:
        data = strict_loads(request.get_data(cache=True))
        if not isinstance(data, dict) or set(data) != {'draft', 'mode', 'native_plan_digest'}:
            raise ValueError('Expected draft, mode and native_plan_digest')
        project, store = _project(project_id)
        return jsonify(panel.review(store, project, load_catalogue(), draft=data['draft'],
                                    mode=data['mode'],
                                    native_plan_digest=data['native_plan_digest']))
    except (ValueError, OSError, LookupError, StoreError, TypeError, KeyError) as exc:
        return _error(exc)
