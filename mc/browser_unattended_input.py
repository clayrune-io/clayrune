"""Authorize agent input before submitting it to the pinned live document."""
from __future__ import annotations

from typing import Any

from flask import jsonify, request

from mc import browser_control_navigation as navigation
from mc import browser_page_controls as pc
from mc import state
from mc.blueprints import browser_routes as br

_PAGE_INPUT = {'navigate', 'mouse', 'wheel', 'text', 'edit', 'key', 'ime', 'back', 'forward', 'reload'}


def _commands(conn: pc.PageConnection, pane: dict[str, Any] | None,
              access: pc.PageAccess, data: dict[str, Any], kind: str) -> list[tuple[str, dict[str, Any]]]:
    if kind == 'navigate':
        url = data.get('url')
        if not isinstance(url, str) or not url.strip():
            raise pc.PageError('bad_request', 'navigate requires a URL', 400)
        url = url.strip()
        if not url.startswith(('https://', 'http://', 'about:')):
            url = 'https://' + url
        access.check(url)
        return [('Page.navigate', {'url': url})]
    if kind in ('back', 'forward'):
        history = conn.call('Page.getNavigationHistory')
        index = history['currentIndex'] + (-1 if kind == 'back' else 1)
        entries = history['entries']
        if not 0 <= index < len(entries):
            return []
        entry = entries[index]
        access.check(entry['url'])
        return [('Page.navigateToHistoryEntry', {'entryId': entry['id']})]
    try:
        return br._input_commands(data, page_scale=pane.get('page_scale', 1.0) if pane else 1.0)
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise pc.PageError('bad_request', 'invalid browser input payload', 400) from exc


def route(data):
    unattended, _ = pc.caller_unattended(
        request, state.agent_sessions, state.tracked_processes, dashboard_input=True)
    if not unattended:
        return None
    access = pc.PageAccess(True, 'input')
    outcome = 'ok'
    try:
        if not isinstance(data, dict):
            raise pc.PageError('bad_request', 'send a JSON object', 400)
        access.set_session(data.get('session_id'))
        kind = data.get('type')
        if not isinstance(kind, str) or kind not in _PAGE_INPUT:
            raise pc.PageError('bad_request', 'unattended input requires a page input type', 400)
        access.action = 'input:' + kind
        with pc.target(access) as (conn, pane):
            page = access.frame(conn)
            with navigation.watch(conn, access, page) as watcher:
                assert watcher is not None
                for method, params in _commands(conn, pane, access, data, kind):
                    pc.assert_same_document(page, navigation.finish(conn, access, watcher))
                    if method.startswith('Input.'):
                        point = {axis: params[axis] for axis in ('x', 'y')} if method.endswith('MouseEvent') else None
                        pc.check_input_target(conn, access, page, point)
                        watcher.check()
                    try:
                        reply = conn.call(method, params)
                    finally:
                        watcher.check()
                    if reply.get('errorText'):
                        raise pc.PageError('cdp_error', 'Chromium could not navigate to the address', 502)
                final = navigation.finish(conn, access, watcher)
        return jsonify(ok=True, url=final['url'], warning=br._UNTRUSTED_CONTENT_WARNING)
    except Exception as exc:
        error = pc.cdp_error(exc, 'input')
        outcome = error.kind
        return jsonify(pc.error_body(error, 'input')), error.status
    finally:
        access.audit(outcome)
