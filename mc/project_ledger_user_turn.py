"""Server-acknowledged human sends as mail-loop evidence."""
from datetime import datetime, timezone
from functools import wraps
import time
from typing import Any, Callable

from flask import g, make_response, request

from mc import caller_attribution, learning_outcomes_store, off_record, project_ledger, state
from mc.core import _log


def _count_for_outcomes(project_id: str, sid: str, at: float, route: Any) -> None:
    """One line per message a person typed after a chat's first, for the
    outcome record (`dispatch` is the route that opens a chat). No text."""
    if state.CONFIG.get('learning_outcomes_enabled') is not True or route == 'dispatch':
        return
    try:
        learning_outcomes_store.record_human_send(
            project_id, sid, datetime.fromtimestamp(at, timezone.utc).isoformat())
    except Exception as exc:
        _log(f'[learning] {project_id}: could not count a send ({type(exc).__name__})')


def track_human_send(handler: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(handler)
    def run(project_id: str, *args: Any, **kwargs: Any) -> Any:
        from mc.blueprints import agent_routes as routes

        at = time.time()
        response = handler(project_id, *args, **kwargs)
        if not request.headers.get('Origin'):
            return response
        try:
            result = make_response(response)
            body, data = result.get_json(silent=True), request.get_json(silent=True)
            if (not isinstance(body, dict) or not body.get('ok') or not body.get('session_id')
                    or not isinstance(data, dict) or data.get('incognito')):
                return result
            sid = body['session_id']
            session = routes.agent_sessions.get(sid, {})
            trigger, _ = caller_attribution.resolve_send(request, routes.agent_sessions, routes.tracked_processes)
            g.send_trigger = trigger   # agent_timeline_authorship reads it: one socket scan per send
            if trigger == 'manual' and not off_record.is_off_record(session):
                project_ledger.observe_user_turn(project_id, sid, at)
                _count_for_outcomes(project_id, sid, at, body.get('route'))
                from mc.lead_checkin_store import Checkins
                if routes.DATA_DIR is not None:
                    store = Checkins(routes.DATA_DIR, project_id)
                    if store.path.is_file():
                        store.seen(sid, at)
            return result
        except Exception as exc:
            _log(f'[project-ledger] {project_id}: could not observe human send ({type(exc).__name__})')
            return response
    return run
