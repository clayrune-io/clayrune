"""The Chats list's opt-in history and app inventory."""
import json
import math
import sys

from flask import Blueprint, jsonify, request

from mc import chat_engine_switch, conversation_pages as history, off_record
from mc.conversation_claude_history import ClaudeHistory
from mc.core import _log
from mc.transcript_inventory import share_inventory

bp = Blueprint('conversation_pages', __name__)
pages = history.ConversationPages()


def _cursor(value: str) -> history.Cursor | None:
    if not value:
        return None
    parts = json.loads(value)
    if (not isinstance(parts, list) or len(parts) != 3
            or type(parts[0]) not in (int, float) or not math.isfinite(parts[0])
            or not all(isinstance(part, str) and part for part in parts[1:])):
        raise ValueError('Invalid cursor')
    return float(parts[0]), parts[1], parts[2]


def _candidate_rows(routes, project_id, project, provider, log):
    claude = ClaudeHistory(project['project_path']) if provider in ('', 'claude') else None
    candidates = []
    heads = {}
    chains = {}
    if claude is not None:
        heads = routes._rollover_lineage(claude.lineage_rows())
        for predecessor, head in heads.items():
            chains.setdefault(head, []).append(predecessor)
        mc_ids = {row['claude_session_id']: row.get('session_id', '') for row in reversed(log)
                  if row.get('claude_session_id')}
        candidates.extend(
            {'provider': 'claude', 'claude_session_id': native_id, 'mtime': file[1],
             'mc_session_id': mc_ids.get(native_id, ''), 'rolled_from': chains.get(native_id, []),
             '_claude_candidate': True}
            for native_id, file in claude.files.items() if native_id not in heads)
    if provider != 'claude':
        native, _ = routes._collect_conversation_rows(
            project_id, project, sys.maxsize, set(), claude_page=([], {}, {}), agent_log=log)
        candidates.extend(row for row in native if not row.get('claude_session_id') or claude is None
                          or row['claude_session_id'] not in claude.files)
    candidates.sort(key=history.row_key)
    candidates = chat_engine_switch.fold_rows(
        candidates, [*log, *routes.agent_sessions.copy().values()])

    def hydrate(batch: list[history.Row]) -> dict[str, history.Row]:
        if not batch or claude is None:
            return {}
        wanted = {row['claude_session_id'] for row in batch}
        related = {predecessor for head in wanted for predecessor in chains.get(head, [])}
        found = {native_id: row for native_id in wanted | related
                 if (row := claude.read(native_id)) is not None}
        rows, _ = routes._collect_conversation_rows(
            project_id, project, sys.maxsize, set(),
            claude_page=([found[native_id] for native_id in wanted if native_id in found], found, heads),
            only_claude=True, agent_log=log)
        return {row['claude_session_id']: row for row in rows}

    return [row for row in candidates if not provider or history.provider_of(row) == provider], hydrate


@bp.get('/api/project/<project_id>/conversation-pages')
@share_inventory
def conversation_pages(project_id: str):
    from mc.blueprints import agent_routes as routes

    try:
        cursor = _cursor(request.args.get('cursor', ''))
        limit = max(1, min(50, int(request.args.get('limit', 20))))
    except (ValueError, OverflowError):
        return jsonify(error='Invalid chat page.'), 400
    provider = request.args.get('provider', '').lower()
    catalog = request.args.get('apps') == '1'
    if catalog and cursor:
        return jsonify(error='Invalid chat page.'), 400
    project = routes.load_project(project_id)
    if not project:
        return jsonify(error='Project not found.'), 404
    project_path = project.get('project_path') or ''
    if not project_path or project_id == routes.INCOGNITO_PROJECT_ID or project.get('_is_incognito_project'):
        return jsonify(rows=[], apps=[], next_cursor=None)
    scope = project_id, project_path, provider
    try:
        registry = off_record.snapshot()
        if registry is None:
            return jsonify(error='Chat privacy information is unavailable.'), 503
        if cursor:
            snapshot = pages.resume(scope, cursor)
            private = history.private_ids(routes._load_agent_log(project_id, strict=True), registry)
            rows, next_cursor = pages.page(cursor[2], snapshot, limit, private, cursor)
            return jsonify(rows=rows, next_cursor=next_cursor)
        log = routes._load_agent_log(project_id, strict=True)
        candidates, hydrate = _candidate_rows(routes, project_id, project, provider, log)
        registry = off_record.snapshot()
        if registry is None:
            return jsonify(error='Chat privacy information is unavailable.'), 503
        private = history.private_ids(log, registry)
        if catalog:
            apps = {history.provider_of(row) for row in candidates
                    if not row.get('_claude_candidate') and history.chat_candidate(row)
                    and history.eligible(row, private)}
            for row in candidates:
                if 'claude' in apps:
                    break
                if row.get('_claude_candidate') and history.eligible(row, private):
                    chat = hydrate([row]).get(row['claude_session_id'])
                    if chat and history.chat_candidate(chat) and history.eligible(chat, private):
                        apps.add('claude')
            return jsonify(rows=[], apps=sorted(apps), next_cursor=None)
        token, snapshot = pages.start(scope, candidates, hydrate)
        rows, next_cursor = pages.page(token, snapshot, limit, private)
        return jsonify(rows=rows, next_cursor=next_cursor)
    except history.ExpiredPage:
        return jsonify(error='This chat list expired. Reload to continue.'), 410
    except history.InvalidBoundary:
        return jsonify(error='Invalid chat page.'), 400
    except Exception as exc:
        _log(f'[conversation-pages] read failed for {project_id}: {exc}', flush=True)
        return jsonify(error='Could not load chats.'), 500
