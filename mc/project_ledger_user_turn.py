"""Server-acknowledged human sends as mail-loop evidence."""
from functools import wraps
import time
from typing import Any, Callable

from flask import make_response, request

from mc import caller_attribution, off_record, project_ledger
from mc.core import _log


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
            if trigger == 'manual' and not off_record.is_off_record(session):
                project_ledger.observe_user_turn(project_id, sid, at)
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
