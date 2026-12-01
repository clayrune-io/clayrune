"""Shared profile grant, request boundary and target binding for browser controls."""
from __future__ import annotations

import json
import math
import re
from contextlib import contextmanager
from functools import wraps
from threading import Lock
from typing import Any, ContextManager, Iterator, Protocol
from urllib.parse import urlsplit

from flask import jsonify, request

from mc import browser_agent_read as policy
from mc import browser_agent_tabs, state
from mc.blueprints import browser_routes as br
from mc.browser_cdp_requests import PageEventHandler, PanePage, TargetChanged
from mc.secrets_caller_attended import caller_unattended


class PageError(Exception):
    def __init__(self, kind: str, detail: str, status: int):
        super().__init__(detail)
        self.kind, self.detail, self.status = kind, detail, status


class PageConnection(Protocol):
    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def events(self, handler: PageEventHandler) -> ContextManager[None]: ...


class PageAccess:
    """Grant and audit context derived from the selected pane, never the body."""
    def __init__(self, unattended: bool, operation: str):
        self.unattended = unattended
        self.action = operation
        self.sid = '-'
        self.profile = None
        self.host = '-'
        self.domains: list[str] = []

    def set_session(self, sid: Any):
        if not isinstance(sid, str) or re.fullmatch(r'[A-Za-z0-9_-]{1,128}', sid) is None:
            raise PageError('bad_request', 'session_id must be a browser session id', 400)
        self.sid = sid

    def bind(self, pane: dict[str, Any]):
        self.profile = pane.get('profile')
        if not self.unattended:
            return
        if self.profile:
            rec = policy.get_policy(self.profile)
            if rec['enabled'] and rec['domains']:
                self.domains = rec['domains']
                return
        self.host = audit_host(pane.get('live_url') or '')
        name = f"profile '{self.profile}'" if self.profile else 'a named profile'
        raise PageError('agent_read_off',
                        f"Use {name} and have a human enable its agents toggle in the "
                        "browser pane with at least one allowed domain.", 403)

    def allows(self, url: str) -> bool:
        return policy.url_allowed(url, self.domains) and not br._is_clayrune_own_origin(url)

    def check(self, url: str, error: str = 'domain_not_allowed'):
        if self.unattended and not self.allows(url):
            host = audit_host(url)
            raise PageError(error, f"The destination {host} is outside profile "
                            f"'{self.profile}'s allowed HTTPS domains.", 403)

    def frame(self, conn: PageConnection, error: str = 'domain_not_allowed') -> dict[str, Any]:
        page = conn.call('Page.getFrameTree')['frameTree']['frame']
        url = page['url'] + (page.get('urlFragment') or '')
        if self.unattended and self.host == '-':
            self.host = audit_host(url)
        if br._is_clayrune_own_origin(url):
            raise PageError('own_origin_blocked', "the pane may not inspect or operate on Clayrune's own origin", 403)
        self.check(url, error)
        return {**page, 'url': url}

    def audit(self, outcome: str):
        if self.unattended:
            br._log(f'[browser] unattended session={self.sid} profile={self.profile or "(throwaway)"} '
                    f'host={self.host} action={self.action} outcome={outcome}', flush=True)


def audit_host(url: str) -> str:
    try:
        return policy.normalize_domain(urlsplit(url).hostname) or '-'
    except ValueError:
        return '-'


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
def target(access: PageAccess) -> Iterator[tuple[PageConnection, dict[str, Any] | None]]:
    tab = browser_agent_tabs.get_tab(access.sid)
    if tab is not None:
        with tab.lock:
            if tab.running():
                access.bind(tab.pane)
                yield tab.page, None
                return
    pane = state.browser_sessions.get(access.sid)
    if not pane or pane.get('status') != 'running':
        raise PageError('unknown_session', 'unknown or stopped browser session', 404)
    with pane.setdefault('page_controls_lock', Lock()):
        access.bind(pane)
        active = pane.get('active_target_id')
        if not active:
            raise PageError('target_not_ready', 'no active page target', 409)
        yield PanePage(pane, active), pane


def page_endpoint(operation: str):
    def decorate(fn):
        @wraps(fn)
        def run():
            unattended, _ = caller_unattended(request, state.agent_sessions, state.tracked_processes)
            access = PageAccess(unattended, operation)
            outcome = 'ok'
            try:
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise PageError('bad_request', 'send a JSON object', 400)
                access.set_session(data.get('session_id'))
                selector = data.get('selector')
                if selector is not None and (
                    not isinstance(selector, str) or not selector.strip() or len(selector) > 4096
                ):
                    raise PageError('bad_request', 'selector must be a non-empty CSS string up to 4096 characters', 400)
                with target(access) as (conn, pane):
                    result = fn(conn, pane, access, data)
                return jsonify(ok=True, **result)
            except Exception as exc:
                error = cdp_error(exc, operation)
                outcome = error.kind
                if not unattended and not isinstance(exc, PageError):
                    br._log(f'[browser] {operation} failed session={access.sid}: {type(exc).__name__}', flush=True)
                return jsonify(error_body(error, operation)), error.status
            finally:
                access.audit(outcome)
        return run
    return decorate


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


_INPUT_TARGET_JS = """((point) => {
    const v = visualViewport;
    const x = point && point.x + v.offsetLeft, y = point && point.y + v.offsetTop;
    let node = point ? document.elementFromPoint(x, y) : document.activeElement;
    while (node?.shadowRoot) {
        const root = node.shadowRoot;
        const child = point ? root.elementFromPoint(x, y) : root.activeElement;
        if (!child || child === node) break;
        node = child;
    }
    return {embedded: !!node?.matches('iframe, frame, object, embed, fencedframe')};
})(__POINT__)"""


def check_input_target(conn: PageConnection, access: PageAccess, page: dict[str, Any],
                       point: dict[str, float] | None):
    # CDP Input can otherwise hit or type into a cross-origin document
    # embedded inside an allowed page. Element actions already use the top DOM.
    if not access.unattended:
        return
    if point and not all(math.isfinite(value) for value in point.values()):
        raise PageError('bad_request', 'input coordinates must be finite', 400)
    result = evaluate(conn, page, _INPUT_TARGET_JS.replace('__POINT__', json.dumps(point)))
    if result.get('embedded') is not False:
        raise PageError('embedded_page', 'unattended input requires a top-level page target', 403)


def input_scale(pane: dict[str, Any] | None) -> float:
    """Convert the layout coordinates CDP receives to /input picture coordinates."""
    return 1 / br._inverse_page_scale(pane.get('page_scale', 1.0)) if pane is not None else 1.0
