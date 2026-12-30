"""Hybrid conversation openings on top of normal dispatch and send."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from flask import has_request_context, jsonify, make_response, request

from mc import lead_conversation
from mc.core import _log

MODE = 'clayrune.thread_entry'
DEFAULT_AGENT = 'default:'


def open_main(project_dir: Path, project: dict, agent: str, expected: str, *,
              load_rows: Callable[[], list[dict]], live_rows: Callable[[], list[dict]],
              start: Callable[[str], str], send: Callable[[str], object]):
    """Keep the read path pure and save the selection on an accepted send."""
    path = lead_conversation.link_path(project_dir, project['id'])
    with lead_conversation.link_lock(path):
        try:
            linked, row = lead_conversation.select(path, project, live_rows() + load_rows(), agent=agent)
        except OSError:
            return jsonify(ok=False, error='Conversation privacy state is unavailable.'), 503
        sid = row['session_id'] if row else ''
        if sid != expected:
            return jsonify(ok=False, error='Main changed. Check the chat before sending again.'), 409
        if sid:
            response = make_response(send(sid))
            body = response.get_json(silent=True)
            if not isinstance(body, dict) or not (body.get('ok') or body.get('queued')) or body.get('delivered') is False:
                return response
            accepted = body.get('session_id') or sid
        else:
            response = accepted = start(uuid4().hex[:12])
        if accepted and accepted != linked:
            try:
                lead_conversation.save_link(path, project, accepted, agent=agent)
            except (OSError, ValueError) as exc:
                _log(f"[main conversation] {project['id']}: link write failed: {exc}")
        return response


def main_send(project_id: str, sid: str, data: dict, task: str, send: Callable):
    data.update(send_mode='queue', require_existing=True)
    return lead_conversation.send_existing(project_id, sid, data, task, send)


def uses_default_agent(character: str) -> bool:
    return character == DEFAULT_AGENT and has_request_context() and bool(request.environ.get(MODE))
