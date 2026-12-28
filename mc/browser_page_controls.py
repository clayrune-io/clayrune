"""Shared profile grant, request boundary and target binding for browser controls."""
from __future__ import annotations

import json
import math
import re
from contextlib import contextmanager
from functools import wraps
from threading import Lock
from time import monotonic, sleep
from typing import Any, Iterator, Protocol
from urllib.parse import urlsplit

from flask import jsonify, request

from mc import browser_agent_read as policy
from mc import browser_action_outcome as outcomes
from mc import browser_http_signin
from mc import browser_agent_tabs, browser_cdp_requests, browser_operate, browser_route_access, browser_session_grant, state
from mc.blueprints import browser_routes as br
from mc.browser_cdp_requests import PanePage, TargetChanged, visible_target
from mc.browser_control_lease import ControlGrant, Lease, LeaseEnded
from mc.secrets_caller_attended import classify_caller


class PageError(Exception):
    def __init__(self, kind: str, detail: str, status: int):
        super().__init__(detail)
        self.kind, self.detail, self.status = kind, detail, status


class PageConnection(Protocol):
    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...


class PageAccess:
    """Grant and audit context derived from the selected pane, never the body."""
    def __init__(self, unattended: bool, operation: str, owner: str | None = None,
                 *, attended: bool = False, chat_cli: bool = False):
        self.unattended = unattended
        self.attended = attended
        self.chat_cli = chat_cli
        self.owner = owner
        self.action = operation
        self.sid = '-'
        self.profile = None
        self.host = '-'
        self.domains: list[str] = []
        self.grant: ControlGrant | None = None
        self.lease: Lease | None = None
        self.pane: dict[str, Any] | None = None
        self.tab_session_id: str | None = None
        self.target_id: str | None = None
        self.has_observation = False

    def set_session(self, sid: Any):
        if not isinstance(sid, str) or re.fullmatch(r'[A-Za-z0-9_-]{1,128}', sid) is None:
            raise PageError('bad_request', 'session_id must be a browser session id', 400)
        self.sid = sid

    @property
    def session_grant(self) -> browser_session_grant.SessionGrant | None:
        return self.grant if isinstance(self.grant, browser_session_grant.SessionGrant) else None

    @property
    def guarded(self) -> bool:
        return self.unattended or self.session_grant is not None

    def bind(self, pane: dict[str, Any], tab: browser_agent_tabs.AgentTab | None = None):
        self.pane = pane
        self.profile = pane.get('profile')
        tab_grant = tab.control.grant if tab and tab.control else None
        if tab_grant is not None and tab is not None and tab.owner != self.owner:
            raise PageError('unknown_session', 'unknown agent control tab', 404)
        if isinstance(tab_grant, browser_session_grant.SessionGrant):
            if not self.attended:
                raise LeaseEnded('the browser chat grant ended')
            if not self.chat_cli:
                raise PageError('chat_cli_required', 'This grant requires the owning chat process.', 403)
            self.grant = tab_grant
            if not tab_grant.current():
                raise LeaseEnded('the browser chat grant ended')
        elif tab_grant is None and self.chat_cli and self.owner and self.profile:
            self.grant = browser_session_grant.find(self.owner, self.profile)
        if self.session_grant is not None:
            if not browser_route_access.pane_uses_pipe(pane):
                raise PageError('pipe_required', browser_route_access.SESSION_PIPE_REQUIRED, 409)
            self.unattended = False
            return
        if not self.unattended:
            return
        if not browser_operate.enabled():
            raise PageError('unattended_operate_disabled',
                            'Unattended browser operate is switched off; a human enables it in Settings.', 403)
        if self.profile:
            self.grant = browser_operate.grant(self.profile)
            if self.grant and self.grant.current():
                if not browser_route_access.pane_uses_pipe(pane):
                    raise PageError('pipe_required', browser_route_access.PIPE_REQUIRED, 409)
                self.domains = list(self.grant.domains)
                return
        self.host = audit_host(pane.get('live_url') or '')
        name = f"profile '{self.profile}'" if self.profile else 'a named profile'
        raise PageError('agent_operate_off', f"Ask a human to set Agent access for {name} "
                        "with at least one allowed domain.", 403)

    def allows(self, url: str) -> bool:
        if grant := self.session_grant:
            return grant.allows(url)
        return policy.url_allowed(url, self.domains) and not br._is_clayrune_own_origin(url)

    def check(self, url: str, error: str = 'domain_not_allowed'):
        if self.guarded and not self.allows(url):
            if self.session_grant is not None:
                raise PageError(error, 'The destination is outside this chat’s approved IP addresses.', 403)
            host = audit_host(url)
            raise PageError(error, f"The destination {host} is outside profile "
                            f"'{self.profile}'s allowed HTTPS domains.", 403)

    def frame(self, conn: PageConnection, *, check_children: bool = False,
              allow_blank: bool = False, expected_document_id: str | None = None) -> dict[str, Any]:
        tree = conn.call('Page.getFrameTree')['frameTree']
        page = tree['frame']
        if expected_document_id is not None and page.get('loaderId') != expected_document_id:
            raise stale_observation()
        url = page['url'] + (page.get('urlFragment') or '')
        if self.guarded and self.host == '-':
            self.host = audit_host(url, session_grant=self.session_grant is not None)
        if br._is_clayrune_own_origin(url):
            raise PageError('own_origin_blocked', "the pane may not inspect or operate on Clayrune's own origin", 403)
        if not (allow_blank and page['url'] == 'about:blank'):
            self.check(url)
        if self.lease and not self.lease.alive():
            self.lease.require_current()
        if self.guarded and check_children:
            for child_url in _child_urls(tree):
                self.check_embedded(child_url)
            if self.lease:
                for child_url in self.lease.remote_frames.copy().values():
                    self.check_embedded(child_url)
        return {**page, 'url': url}

    def check_embedded(self, url: str):
        if not url:
            raise PageError('target_not_ready', 'a child frame is still loading', 409)
        if url not in ('about:blank', 'about:srcdoc') and not self.allows(url):
            raise PageError('embedded_page', 'a child frame is outside the approved sites', 403)

    def blocked_since(self, count: int):
        if self.lease and self.lease.refused[0] > count:
            raise PageError('redirect_off_list', 'Chromium blocked a document request outside the approved sites', 403)

    def observation(self, page: dict[str, Any]) -> dict[str, str]:
        document_id = page.get('loaderId')
        if not self.target_id or not document_id:
            raise PageError('target_not_ready', 'the browser document is still opening', 409)
        return {'target_id': self.target_id, 'document_id': document_id}

    def observed_frame(self, conn: PageConnection, data: dict[str, Any], *,
                       check_children: bool = False) -> dict[str, Any]:
        if self.has_observation and data['target_id'] != self.target_id:
            raise stale_observation()
        return self.frame(conn, check_children=check_children,
                          expected_document_id=data['document_id'] if self.has_observation else None)

    def audit(self, outcome: str):
        if self.guarded:
            kind = f'attended owner={self.owner}' if self.session_grant else 'unattended'
            suffix = ' grant=session' if self.session_grant else ''
            br._log(f'[browser] {kind} session={self.sid} profile={self.profile or "(throwaway)"} '
                    f'host={self.host} action={self.action} outcome={outcome}{suffix}', flush=True)


def audit_host(url: str, *, session_grant: bool = False) -> str:
    if session_grant:
        return str(browser_session_grant.url_ip(url) or '-')
    try:
        return policy.normalize_domain(urlsplit(url).hostname) or '-'
    except (ValueError, TypeError, AttributeError):
        return '-'


def _child_urls(tree: dict[str, Any]) -> Iterator[str]:
    for child in tree.get('childFrames', []):
        frame = child['frame']
        yield frame.get('unreachableUrl') or frame['url']
        yield from _child_urls(child)


def guidance(operation: str) -> str:
    if operation == 'screenshot':
        return 'Do not fall back to curl, wget, or your own capture. Report the failure and stop.'
    suffix = ' An action that timed out may already have run. Check the page before retrying.' if operation == 'act' else ''
    return 'Do not fall back to curl, wget, or another way to read or operate the page. Report the failure.' + suffix


def error_body(exc: PageError, operation: str, *, suggest_session_grant: bool = False) -> dict[str, Any]:
    advice = ('Take another screenshot or get a fresh element map before acting.'
              if exc.kind == 'stale' else guidance(operation))
    if suggest_session_grant and exc.status == 403:
        advice = f'{browser_session_grant.GUIDANCE}. {advice}'
    return {'ok': False, 'error': exc.kind, 'detail': exc.detail, 'guidance': advice}


def stale_observation() -> PageError:
    return PageError('stale', 'the observed browser tab or document changed', 409)


def cdp_error(exc: Exception, operation: str) -> PageError:
    if isinstance(exc, PageError):
        return exc
    if isinstance(exc, browser_cdp_requests.DocumentChanged):
        return stale_observation()
    if isinstance(exc, browser_cdp_requests.AddressBlocked):
        return PageError('domain_not_allowed', str(exc), 403)
    if isinstance(exc, TargetChanged):
        return PageError('target_changed', str(exc), 409)
    if isinstance(exc, browser_agent_tabs.LeaseUnavailable):
        return PageError('lease_unavailable', str(exc), 502)
    if isinstance(exc, LeaseEnded):
        return PageError('lease_ended', str(exc), 409)
    if isinstance(exc, TimeoutError):
        return PageError('cdp_timeout', f'browser {operation} timed out', 504)
    websocket = br._import_ws()
    if isinstance(exc, getattr(websocket, 'WebSocketTimeoutException', ())):
        return PageError('cdp_timeout', f'browser {operation} timed out', 504)
    return PageError('cdp_error', f'browser {operation} failed', 502)


@contextmanager
def target(access: PageAccess, data: dict[str, Any]) -> Iterator[tuple[PageConnection, dict[str, Any] | None]]:
    tab = browser_agent_tabs.get_tab(access.sid)
    pane = tab.pane if tab is not None else state.browser_sessions.get(access.sid)
    if not pane or pane.get('status') != 'running':
        raise PageError('unknown_session', 'unknown or stopped browser session', 404)
    access.bind(pane, tab)
    if access.guarded:
        yield from _control_target(pane, tab, access, data)
        return
    if tab is not None and tab.control is None:
        with tab.lock:
            if not tab.running():
                raise PageError('unknown_session', 'the requested agent tab is stopped', 404)
            access.target_id = tab.target_id
            yield tab.page, None
            return
    with pane.setdefault('page_controls_lock', Lock()):
        expected = tab.target_id if tab is not None else None
        if tab is not None and expected is None:
            raise PageError('target_not_ready', 'the requested agent tab is still opening', 409)
        access.target_id = visible_target(pane, expected)
        disposition = pane.get('page_disposition', {}).get(access.target_id)
        if (disposition in ('agent-control', 'agent-popup')
                or pane.get('tabs', {}).get(access.target_id, {}).get('agent_control')):
            raise PageError('control_lease_required', 'An agent control tab requires its owning chat or session.', 403)
        yield PanePage(pane, access.target_id), pane


def _control_target(pane, tab, access: PageAccess, data):
    if not access.owner:
        raise PageError('caller_unknown', 'a verified managed agent session is required', 403)
    if tab is not None and (tab.control is None or tab.owner != access.owner):
        raise PageError('unknown_session', 'unknown agent control tab', 404)
    grant = access.grant
    if grant is None:
        raise LeaseEnded('the browser control lease ended')
    tab = tab or browser_agent_tabs.control_tab(pane, access.owner, grant)
    with tab.lock:
        lease = tab.control
        if lease is None or lease.grant is not grant or not lease.alive():
            raise PageError('lease_ended', 'the browser control lease ended', 409)
        access.lease = lease
        access.tab_session_id = tab.handle
        lease.touch()
        try:
            first_use = tab.target_id is None
            explicit_navigation = access.action in ('act', 'launch') and data.get('action') == 'navigate'
            if first_use:
                if access.has_observation:
                    raise stale_observation()
                start = None
                if explicit_navigation and not (access.action == 'launch' and data.get('url') == 'about:blank'):
                    navigation_url(access, data.get('url'))
                elif not explicit_navigation:
                    human = pane.get('last_human_target_id') or pane.get('root_target_id')
                    if not human:
                        raise PageError('target_not_ready', 'the dashboard tab is not ready', 409)
                    start = access.frame(PanePage(pane, human, require_active=False))['url']
                tab.open(None)
            target_id = tab.target_id
            if target_id is None:
                raise PageError('target_not_ready', 'the agent tab is not ready', 409)
            access.target_id = target_id
            until = monotonic() + 3
            while target_id not in pane.get('tabs', {}):
                if monotonic() >= until or not lease.alive():
                    raise PageError('target_not_ready', 'the agent tab is not ready', 409)
                sleep(0.025)
            conn = PanePage(pane, target_id, require_active=False, lease=lease)
            if first_use:
                access.frame(conn, check_children=True, allow_blank=True)
                if start is not None:
                    navigate(conn, access, start)
            yield conn, None
        except Exception:
            if tab.target_id is None:
                tab.close()
            raise
        finally:
            lease.touch()


def navigation_url(access: PageAccess, url: Any) -> str:
    if access.session_grant is not None:
        access.host = audit_host(url, session_grant=True)
        access.check(url)
        return url
    if access.attended and browser_session_grant.url_ip(url) is not None:
        raise PageError('domain_not_allowed', 'The destination requires a chat grant for its IP address.', 403)
    if not isinstance(url, str) or not policy.url_host(url) or br._is_clayrune_own_origin(url):
        raise PageError('bad_request', 'provide a valid HTTPS destination', 400)
    access.check(url)
    return url


def navigate(conn: PageConnection, access: PageAccess, url: str):
    url = navigation_url(access, url)
    count = access.lease.refused[0] if access.lease else 0
    window = (outcomes.ActionWindow(access.pane, access.target_id, outcomes.checkpoint(access.pane))
              if access.lease and access.pane is not None and access.target_id else None)
    result = conn.call('Page.navigate', {'url': url})
    access.blocked_since(count)
    if window and (result.get('errorText') == 'net::ERR_INVALID_AUTH_CREDENTIALS' or any(
            notice['kind'] == 'http_signin_human_only' for notice in window.fields().get('notices', []))):
        raise PageError('http_signin_human_only', browser_http_signin.HUMAN_ONLY, 409)
    if result.get('errorText') or result.get('isDownload'):
        raise PageError('navigation_failed', 'the page did not load', 502)
    return access.frame(conn)


def page_endpoint(operation: str):
    def decorate(fn):
        @wraps(fn)
        def run():
            att = browser_route_access.attribution()
            unattended, _, owner = classify_caller(
                request, state.agent_sessions, state.tracked_processes, attribution=att)
            attended = not unattended and bool(owner)
            data = request.get_json(silent=True)
            navigating = operation == 'act' and isinstance(data, dict) and data.get('action') == 'navigate'
            if owner and isinstance(data, dict):
                sid = data.get('session_id')
                tab = browser_agent_tabs.get_tab(sid) if isinstance(sid, str) and sid.startswith('agent-tab-') else None
                if navigating or (tab and tab.control):
                    unattended = True
            access = PageAccess(unattended, operation, owner, attended=attended,
                                chat_cli=attended and browser_route_access.chat_cli_caller(att))
            outcome = 'ok'
            action_window = None
            try:
                if unattended and not attended and not browser_operate.enabled():
                    raise PageError('unattended_operate_disabled',
                                    'Unattended browser operate is switched off; a human enables it in Settings.', 403)
                if not isinstance(data, dict):
                    raise PageError('bad_request', 'send a JSON object', 400)
                access.set_session(data.get('session_id'))
                selector = data.get('selector')
                if selector is not None and (
                    not isinstance(selector, str) or not selector.strip() or len(selector) > 4096
                ):
                    raise PageError('bad_request', 'selector must be a non-empty CSS string up to 4096 characters', 400)
                if operation == 'act' and data.get('action') != 'navigate':
                    access.has_observation = (selector is not None
                        or (data.get('action') == 'click' and ('x' in data or 'y' in data))
                        or 'target_id' in data or 'document_id' in data)
                    if access.has_observation and not all(
                        isinstance(data.get(key), str) and 0 < len(data[key]) <= 128
                        for key in ('target_id', 'document_id')
                    ):
                        raise PageError('bad_request',
                                        'provide target_id and document_id from a browser observation', 400)
                with target(access, data) as (conn, pane):
                    if (operation == 'act' and data.get('action') in ('click', 'navigate', 'check', 'uncheck')
                            and access.pane is not None and access.target_id is not None):
                        action_window = outcomes.ActionWindow(access.pane, access.target_id,
                                                              outcomes.checkpoint(access.pane))
                    result = fn(conn, pane, access, data)
                if access.tab_session_id:
                    result['session_id'] = access.tab_session_id
                if action_window is not None:
                    result.update(action_window.fields())
                return jsonify(ok=True, **result)
            except Exception as exc:
                error = cdp_error(exc, operation)
                if access.has_observation and error.kind == 'target_changed':
                    error = stale_observation()
                outcome = error.kind
                if not unattended and not isinstance(exc, PageError):
                    br._log(f'[browser] {operation} failed session={access.sid}: {type(exc).__name__}', flush=True)
                body = error_body(error, operation, suggest_session_grant=attended and navigating)
                if action_window is not None:
                    body.update(action_window.fields())
                return jsonify(body), error.status
            finally:
                access.audit(outcome)
        return run
    return decorate


def assert_same_document(before: dict[str, Any], after: dict[str, Any]):
    if (before['loaderId'], before['url']) != (after['loaderId'], after['url']):
        raise PageError('target_changed', 'the page navigated during the operation', 409)


def document_connection(conn: PageConnection, page: dict[str, Any], *,
                        allow_inactive: bool = False) -> PageConnection:
    if isinstance(conn, browser_cdp_requests.PanePage):
        return conn.for_document(page['loaderId'], allow_inactive=allow_inactive)
    return conn


def evaluate(conn: PageConnection, page: dict[str, Any], script: str, *,
             recheck_document: bool = False, user_gesture: bool = False) -> dict[str, Any]:
    world = conn.call('Page.createIsolatedWorld', {'frameId': page['id'], 'worldName': 'clayrune-page-controls'})
    if recheck_document:
        frame = conn.call('Page.getFrameTree')['frameTree']['frame']
        assert_same_document(page, {**frame, 'url': frame['url'] + (frame.get('urlFragment') or '')})
    expression = ('(() => { if (location.href !== ' + json.dumps(page['url']) +
                  ') return {error:"target_changed"}; return (' + script + '); })()')
    params = {'contextId': world['executionContextId'], 'returnByValue': True, 'expression': expression}
    if user_gesture:
        params['userGesture'] = True
    try:
        data = conn.call('Runtime.evaluate', params)
    except browser_cdp_requests.DispatchedTargetChanged as exc:
        if not user_gesture or exc.result is None:
            raise
        # A returned result can still distinguish a rejected click from one
        # that ran. Preflight reads never enter this reply handler.
        data = exc.result
        changed = True
    else:
        changed = False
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
    if changed and not result.get('error'):
        result['tab_changed'] = True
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
    if not access.guarded:
        return
    if point and not all(math.isfinite(value) for value in point.values()):
        raise PageError('bad_request', 'input coordinates must be finite', 400)
    assert_same_document(page, access.frame(conn, check_children=True))
    result = evaluate(conn, page, _INPUT_TARGET_JS.replace('__POINT__', json.dumps(point)))
    if result.get('embedded') is not False:
        raise PageError('embedded_page', 'unattended input requires a top-level page target', 403)


def input_scale(pane: dict[str, Any] | None, visual_scale: float) -> float:
    """Convert the layout coordinates CDP receives to /input picture coordinates."""
    return 1 / br._inverse_page_scale(visual_scale) if pane is not None else 1.0
