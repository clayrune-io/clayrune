"""Record server-attributed sends without retaining a second copy of chat text."""
from __future__ import annotations

from contextlib import closing
from functools import wraps
from hashlib import sha256
from pathlib import Path
import sqlite3
import time

from flask import g, make_response, request

from mc import caller_attribution, lead_conversation, off_record
from mc.core import _log
from mc.project_ledger import Ledger


def fingerprint(text: str) -> str:
    return sha256(text.replace('\r\n', '\n').strip().encode()).hexdigest()


class Authorship:
    def __init__(self, projects: Path, project: str):
        self.path = projects.parent / 'timeline-authorship' / (sha256(project.encode()).hexdigest() + '.sqlite3')

    def record(self, session: str, message: str, who: str, at: float):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS sends (session TEXT, hash TEXT, who TEXT, at REAL)')
            db.execute('INSERT INTO sends VALUES (?, ?, ?, ?)', (session, fingerprint(message), who, at))

    def snapshot(self) -> dict[str, dict[str, list[tuple[str, float]]]]:
        sends: dict[str, dict[str, list[tuple[str, float]]]] = {}
        if self.path.is_file():
            with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                for session, digest, who, at in db.execute('SELECT session, hash, who, at FROM sends ORDER BY at'):
                    sends.setdefault(session, {}).setdefault(digest, []).append((who, at))
        return sends


def confirmed_sessions(projects: Path, project: str) -> set[str]:
    path = Ledger(projects, project).path
    if not path.is_file():
        return set()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        return {sid for sid, in db.execute("SELECT id FROM facts WHERE kind = 'user_turn'")}


def track_accepted(field: str):
    """Observe normal dispatch/send acknowledgements without changing delivery."""
    def decorate(handler):
        @wraps(handler)
        def wrapped(project_id, *args, **kwargs):
            start = time.time()
            response = handler(project_id, *args, **kwargs)
            if not isinstance(data := request.get_json(silent=True), dict) or data.get('incognito'):
                return response
            if field == 'task' and data.get('conversation') == 'main' and request.environ.get(lead_conversation.REOPENING):
                # The Main dispatcher passed this request to the regular send
                # route, which already owns the receipt for that message.
                return response
            message = data.get(field)
            if not isinstance(message, str) or not message.strip():
                return response
            result = make_response(response)
            if result.status_code >= 300 or not isinstance(body := result.get_json(silent=True), dict):
                return result
            sid = body.get('session_id')
            if (not isinstance(sid, str) or not sid or body.get('delivered') is False
                    or not (body.get('ok') or body.get('queued'))):
                return result
            from mc.blueprints import agent_routes as routes
            try:
                session = routes.agent_sessions.get(sid)
                if (routes.DATA_DIR is not None and session and session.get('project_id') == project_id
                        and not off_record.is_off_record(session)):
                    human = False
                    if request.headers.get('Origin'):
                        trigger = g.get('send_trigger') or caller_attribution.resolve_send(
                            request, routes.agent_sessions, routes.tracked_processes)[0]
                        human = trigger == 'manual'
                    Authorship(Path(routes.DATA_DIR), project_id).record(sid, message, 'human' if human else 'agent', start)
                    if human and (field == 'message' or data.get('conversation') in ('main', 'thread')):
                        body['timeline_send_at'] = start
                        result.set_data(result.json_module.dumps(body))
            except (OSError, sqlite3.Error) as exc:
                _log(f'[agent timeline] could not record send authorship: {exc}')
            return result
        return wrapped
    return decorate
