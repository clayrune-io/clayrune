"""Shared request boundary and target binding for attended browser controls."""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from functools import wraps
from threading import Lock
from typing import Any, Iterator, Protocol

from flask import jsonify, request

from mc import browser_agent_tabs, state
from mc.blueprints import browser_routes as br
from mc.browser_cdp_requests import PanePage, TargetChanged
from mc.secrets_caller_attended import caller_unattended


class PageError(Exception):
    def __init__(self, kind: str, detail: str, status: int):
        super().__init__(detail)
        self.kind, self.detail, self.status = kind, detail, status


class PageConnection(Protocol):
    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...


def guidance(operation: str) -> str:
    if operation == 'screenshot':
        return 'Do not fall back to curl, wget, or your own capture. Report the failure and stop.'
    suffix = ' An action that timed out may already have run. Check the page before retrying.' if operation == 'act' else ''
    return 'Do not fall back to curl, wget, or another way to read or operate the page. Report the failure.' + suffix


def error_body(exc: PageError, operation: str) -> dict[str, Any]:
    return {'ok': False, 'error': exc.kind, 'detail': exc.detail, 'guidance': guidance(operation)}


def cdp_error(exc: Exception, operation: str) -> PageError:
    if isinstance(exc, PageError):
        return exc
    if isinstance(exc, TargetChanged):
        return PageError('target_changed', str(exc), 409)
    if isinstance(exc, TimeoutError):
        return PageError('cdp_timeout', f'browser {operation} timed out', 504)
    websocket = br._import_ws()
    if isinstance(exc, getattr(websocket, 'WebSocketTimeoutException', ())):
        return PageError('cdp_timeout', f'browser {operation} timed out', 504)
    return PageError('cdp_error', f'browser {operation} failed', 502)


@contextmanager
def _target(sid: str) -> Iterator[tuple[PageConnection, dict[str, Any] | None]]:
    tab = browser_agent_tabs.get_tab(sid)
    if tab is not None:
        with tab.lock:
            if tab.running():
                yield tab.page, None
                return
    pane = state.browser_sessions.get(sid)
    if not pane or pane.get('status') != 'running':
        raise PageError('unknown_session', 'unknown or stopped browser session', 404)
    with pane.setdefault('page_controls_lock', Lock()):
        active = pane.get('active_target_id')
        if not active:
            raise PageError('target_not_ready', 'no active page target', 409)
        yield PanePage(pane, active), pane


def page_endpoint(operation: str):
    def decorate(fn):
        @wraps(fn)
        def run():
            sid = None
            try:
                unattended, reason = caller_unattended(request, state.agent_sessions, state.tracked_processes)
                if unattended:
                    br._log(f'[browser] {operation} refused: {reason}', flush=True)
                    raise PageError('unattended_blocked', 'this operation requires an attributed manual chat', 403)
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise PageError('bad_request', 'send a JSON object', 400)
                sid = data.get('session_id')
                if not isinstance(sid, str) or re.fullmatch(r'[A-Za-z0-9_-]{1,128}', sid) is None:
                    raise PageError('bad_request', 'session_id must be a browser session id', 400)
                selector = data.get('selector')
                if selector is not None and (
                    not isinstance(selector, str) or not selector.strip() or len(selector) > 4096
                ):
                    raise PageError('bad_request', 'selector must be a non-empty CSS string up to 4096 characters', 400)
                with _target(sid) as (conn, pane):
                    result = fn(conn, pane, sid, data)
                return jsonify(ok=True, **result)
            except Exception as exc:
                if not isinstance(exc, PageError):
                    br._log(f'[browser] {operation} failed session={sid}: {type(exc).__name__}', flush=True)
                error = cdp_error(exc, operation)
                return jsonify(error_body(error, operation)), error.status
        return run
    return decorate


def frame(conn: PageConnection) -> dict[str, Any]:
    result = conn.call('Page.getFrameTree')['frameTree']['frame']
    if br._is_clayrune_own_origin(result['url']):
        raise PageError('own_origin_blocked', "the pane may not inspect or operate on Clayrune's own origin", 403)
    return {**result, 'url': result['url'] + (result.get('urlFragment') or '')}


def assert_same_document(before: dict[str, Any], after: dict[str, Any]):
    if (before['loaderId'], before['url']) != (after['loaderId'], after['url']):
        raise PageError('target_changed', 'the page navigated during the operation', 409)


def evaluate(conn: PageConnection, page: dict[str, Any], script: str) -> dict[str, Any]:
    world = conn.call('Page.createIsolatedWorld', {'frameId': page['id'], 'worldName': 'clayrune-page-controls'})
    expression = ('(() => { if (location.href !== ' + json.dumps(page['url']) +
                  ') return {error:"target_changed"}; return (' + script + '); })()')
    data = conn.call('Runtime.evaluate', {'contextId': world['executionContextId'],
                                        'returnByValue': True, 'expression': expression})
    if data.get('exceptionDetails'):
        raise PageError('cdp_error', 'could not evaluate the page operation', 502)
    result = data.get('result', {}).get('value')
    if not isinstance(result, dict):
        raise PageError('cdp_error', 'unexpected page operation result', 502)
    errors = {
        'invalid_selector': ('bad_request', 'selector is not valid CSS', 400),
        'selector_not_found': ('selector_not_found', 'no element matched the given selector', 404),
        'target_changed': ('target_changed', 'the page navigated during the operation', 409),
    }
    if result.get('error') in errors:
        raise PageError(*errors[result['error']])
    return result


def input_scale(pane: dict[str, Any] | None) -> float:
    """Convert the layout coordinates CDP receives to /input picture coordinates."""
    return 1 / br._inverse_page_scale(pane.get('page_scale', 1.0)) if pane is not None else 1.0
