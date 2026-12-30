"""Read a project agent's conversation timeline under the dashboard API gate."""
from functools import lru_cache
import json
import math
from pathlib import Path
import sqlite3

from flask import Blueprint, jsonify, request

from mc import agent_timeline_authorship, lead_conversation, off_record, split_send
from mc.agent_timeline import Timeline
from mc.core import _log
from mc.thread_feed import ExpiredFeed

bp = Blueprint('agent_timeline', __name__)
timeline = Timeline()


@lru_cache(maxsize=16)
def _rows(path, stamp, size, project_id):
    from mc.blueprints import agent_routes
    return agent_routes._load_agent_log(project_id, strict=True)


def _history(routes, project_id):
    path = routes._agent_log_path(project_id)
    try:
        info = path.stat()
    except FileNotFoundError:
        return []
    return _rows(path, info.st_mtime_ns, info.st_size, project_id)


def _cursor(value, *, topic):
    if not value:
        return None
    cursor = json.loads(value)
    if (not isinstance(cursor, list) or len(cursor) != (3 if topic else 4)
            or type(cursor[0]) not in (int, float) or not math.isfinite(cursor[0])
            or not all(isinstance(key, str) for key in cursor[1:])):
        raise ValueError('invalid cursor')
    return tuple(cursor)


@bp.get('/api/project/<project_id>/agent-timeline')
def agent_timeline(project_id):
    from mc.blueprints import agent_routes as routes

    agent = request.args.get('agent', '')
    topic = request.args.get('topic', '')
    if not agent or len(agent) > 160:
        return jsonify(error='An agent identity is required.'), 400
    try:
        before = _cursor(request.args.get('before', ''), topic=topic)
        limit = max(1, min(100, int(request.args.get('limit', 40))))
    except (ValueError, OverflowError):
        return jsonify(error='Invalid timeline pagination.'), 400
    project = routes.load_project(project_id)
    if not project:
        return jsonify(error='Project not found.'), 404
    if project.get('_is_incognito_project') or project_id == routes.INCOGNITO_PROJECT_ID:
        return jsonify(main_id='', topics=[], threads=[], items=[], next_cursor=None)
    try:
        projects_dir = Path(routes.DATA_DIR)
        registry = off_record.snapshot()
        if registry is None:
            return jsonify(error='Conversation privacy state is unavailable.'), 503
        rows = _history(routes, project_id)
        live = [dict(s) for s in routes.agent_sessions.copy().values() if s.get('project_id') == project_id]
        _, main = lead_conversation.select(lead_conversation.link_path(projects_dir, project_id),
                                           project, live + rows, agent=agent, registry=registry)
        records = list(split_send.Store(projects_dir.parent / 'split-sends').records(project_id))
        confirmed = agent_timeline_authorship.confirmed_sessions(projects_dir, project_id)
        authorship = agent_timeline_authorship.Authorship(projects_dir, project_id).snapshot()
        data = timeline.page(project_path=project.get('project_path') or '', agent=agent,
                             rows=rows, live=live, records=records, registry=registry, confirmed=confirmed,
                             sends=authorship, before=before, limit=limit, topic_id=topic,
                             run=request.args.get('run', '')[:160],
                             main_id=main['session_id'] if main else '', project_id=project_id,
                             name_cache=projects_dir.parent / 'thread-names' / f'{project_id}.json')
    except ExpiredFeed as exc:
        return jsonify(error=str(exc), code='feed_expired'), 409
    except (OSError, ValueError, sqlite3.Error) as exc:
        _log(f'[agent timeline] {project_id}: history unavailable: {exc}')
        return jsonify(error='Conversation history is temporarily unavailable.'), 503
    response = jsonify(data)
    response.headers['Cache-Control'] = 'no-store'
    return response
