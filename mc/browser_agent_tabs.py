"""MC-1079: handles for background tabs in an already-running pane browser.

These are targets, never browser/process sessions. The existing hidden-tab
disposition keeps them and their popups away from the pane's focus/stream.
Public managed launches use control leases. Trusted server-side callers may
still adopt an unguarded background tab for their own workflow.
"""
from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from mc import browser_first_load
from mc.browser_operate import Grant
from mc.browser_control_lease import ControlGrant, Lease
from mc.core import _log

_tabs: dict[str, AgentTab] = {}
_lock = threading.RLock()


class AdoptionError(RuntimeError):
    """A failed open with a retained target the caller can still Stop."""
    def __init__(self, handle: str):
        super().__init__('agent tab open failed; cleanup needs retry')
        self.handle = handle


class LeaseUnavailable(RuntimeError):
    pass


def _br():
    from mc.blueprints import browser_routes
    return browser_routes


class AgentTab:
    def __init__(self, pane: dict, project_id: str | None):
        self.pane = pane
        self.project_id = project_id
        self.handle = 'agent-tab-' + uuid.uuid4().hex[:12]
        self.marker = 'about:blank#clayrune-hidden-read-' + uuid.uuid4().hex
        self.target_id: str | None = None
        self.browser: Any = None
        self.page: Any = None
        self.url = self.marker
        self.lock = threading.RLock()
        self.control: Lease | None = None
        self.owner: str | None = None

    def open(self, url: str | None) -> None:
        from mc.browser_hidden_read import _Conn
        br = _br()
        self.pane.setdefault('hidden_read_urls', set()).add(self.marker)
        try:
            self.browser = _Conn(br._cdp_browser_conn(self.pane, br._cdp_version(self.pane), timeout=5))
            self.target_id = self.browser.call('Target.createTarget', {
                'url': self.marker, 'background': True})['targetId']
            # Pin the disposition before navigating away from the marker.
            self.pane.setdefault('page_disposition', {})[self.target_id] = (
                'agent-control' if self.control else 'hidden')
            if self.control:
                if not self.control.ready.wait(5) or not self.control.alive():
                    raise LeaseUnavailable('Chromium did not arm document interception')
                # Guarded commands use the pane reader's CDP session so capture
                # can share its screencast lifecycle.
                self.browser.close()
                self.browser = None
                return
            transport = br._cdp_transport(self.pane)
            address = ('pipe:' + str(self.target_id) if transport is not None else
                       f"ws://127.0.0.1:{self.pane.get('port')}/devtools/page/{self.target_id}")
            self.page = _Conn(br._cdp_page_conn(self.pane, {
                'id': self.target_id, 'webSocketDebuggerUrl': address}, timeout=5))
            self.page.call('Page.enable')
            ua = (br._mobile_ua_override(self.pane) if self.pane.get('device_mode') == 'mobile'
                  else self.pane.get('ua_override'))
            if ua:
                self.page.call('Network.setUserAgentOverride', ua)
            if self.pane.get('device_mode') == 'mobile':
                vw, vh = self.pane.get('view') or (br.VIEW_W, br.VIEW_H)
                method, params = br._mobile_metrics_cmd(vw, vh, self.pane.get('dpr', 1))
                self.page.call(method, params)
            self.page.call('Emulation.setFocusEmulationEnabled', {'enabled': True})
            if url is not None:
                page = self.page
                browser_first_load.load(lambda: page.call('Page.navigate', {'url': url}))
                self.url = url
        except Exception:
            try:
                self.close()
            except Exception as e:
                _log(f'[browser-agent-tab] failed-open cleanup failed: {type(e).__name__}', flush=True)
            raise

    def running(self) -> bool:
        if self.pane.get('status') != 'running':
            return False
        if self.control:
            return self.target_id is not None and self.control.alive()
        return self.page is not None

    def evaluate(self, expression: str) -> tuple[bool, Any]:
        with self.lock:
            try:
                result = self.page.call('Runtime.evaluate', {
                    'expression': expression, 'returnByValue': True, 'awaitPromise': False})
                if result.get('exceptionDetails') or result.get('result', {}).get('subtype') == 'error':
                    return False, 'eval_exception'
                return True, result.get('result', {}).get('value')
            except Exception as e:
                return False, f'cdp_error:{type(e).__name__}'

    def _refuse_if_on_own_origin(self, strict: bool) -> None:
        """SF33: read where the tab IS (the browser's own `location.href`, the
        way route('read') does) and refuse when that is Clayrune's own origin.
        A page in the pane's Chromium sends a real Origin header, so a tab
        redirected onto the dashboard must not be clickable or typeable. On
        refusal the tab is moved to about:blank so it is not left parked there.
        `strict`: an unreadable address also refuses (fail closed); after a
        navigate it does not, since every later input re-checks."""
        br = _br()
        ok, href = self.evaluate('location.href')
        if not ok or not isinstance(href, str):
            if strict:
                raise RuntimeError('agent tab address unreadable')
            return
        if br._is_clayrune_own_origin(href):
            try:
                self.page.call('Page.navigate', {'url': 'about:blank'})
                self.url = 'about:blank'
            except Exception as e:
                _log(f'[browser-agent-tab] move-off own origin failed: {type(e).__name__}', flush=True)
            raise PermissionError("the browser pane may not act on Clayrune's own origin")

    def input(self, data: dict) -> None:
        br = _br()
        with self.lock:
            if data.get('type') == 'navigate':
                url = (data.get('url') or '').strip()
                if url and not url.startswith(('http://', 'https://', 'about:')):
                    url = 'https://' + url
                if br._is_clayrune_own_origin(url):
                    raise PermissionError("the browser pane may not navigate to Clayrune's own origin")
                self._refuse_if_on_own_origin(strict=True)
                self.page.call('Page.navigate', {'url': url})
                self.url = url
                self._refuse_if_on_own_origin(strict=False)
            else:
                self._refuse_if_on_own_origin(strict=True)
                for method, params in br._input_commands(data):
                    self.page.call(method, params)

    def close(self) -> None:
        with self.lock:
            if self.control and self.pane.get('status') == 'running' and self.target_id:
                self.control.revoke()
                self.pane['cmd_queue'].put(('_close_guarded_tab', {'target_id': self.target_id}))
                # Keep its registration until Chromium actually confirms close.
                if self.browser is not None:
                    self.browser.close()
                    self.browser = None
                return
            if self.browser is not None and self.target_id:
                # On failure retain the handle and disposition for a retry; never
                # fall back to closing Chromium or removing its saved profile.
                if self.pane.get('status') == 'running' and (not self.control or not self.control.stopped):
                    result = self.browser.call('Target.closeTarget', {'targetId': self.target_id}, timeout=3)
                    if result.get('success') is False:
                        raise RuntimeError('target could not be closed')
            for conn in (self.page, self.browser):
                if conn is not None:
                    conn.close()
            self.page = self.browser = None
            self._forget()

    def _forget(self):
        self.pane.get('hidden_read_urls', set()).discard(self.marker)
        if not self.control:
            self.pane.get('page_disposition', {}).pop(self.target_id, None)
        with _lock:
            self.pane.get('control_lease_markers', {}).pop(self.marker, None)
            _tabs.pop(self.handle, None)
            if self.owner and self.pane.get('control_tabs', {}).get(self.owner) is self:
                self.pane['control_tabs'].pop(self.owner, None)


def control_tab(pane: dict, owner: str, grant: ControlGrant) -> AgentTab:
    """Reserve one tab per verified caller. Its caller holds the lock to open it."""
    with _lock:
        by_owner = pane.setdefault('control_tabs', {})
        tab = by_owner.get(owner)
        if tab is not None and tab.control is not None and tab.control.grant is grant and tab.control.alive():
            return tab
        tab = AgentTab(pane, pane.get('project_id'))
        tab.owner = owner
        tab.control = Lease(tab.marker, grant.profile, grant.domains if isinstance(grant, Grant) else (), grant)
        pane.setdefault('control_lease_markers', {})[tab.marker] = tab.control
        by_owner[owner] = tab
        _tabs[tab.handle] = tab
        return tab


def control_destroyed(pane: dict, target_id: str):
    """Release the connection after Chromium confirms the control tab is gone."""
    with _lock:
        tab = next((tab for tab in _tabs.values()
                    if tab.pane is pane and tab.control
                    and target_id in (tab.control.root, tab.target_id)), None)
    if tab and tab.control:
        tab.control.revoke()
        tab._forget()


def adopt(pane: dict, url: str, project_id: str | None) -> dict:
    tab = AgentTab(pane, project_id)
    with _lock:
        _tabs[tab.handle] = tab
    try:
        tab.open(url)
    except Exception as e:
        with _lock:
            retained = tab.handle in _tabs
        if retained:
            raise AdoptionError(tab.handle) from e
        raise
    return {'session_id': tab.handle, 'browser_session_id': pane['session_id'],
            'target_id': tab.target_id, 'agent_tab': True, 'reused': True,
            'url': url, 'profile': pane.get('profile')}


def browser_closed(pane: dict) -> None:
    with _lock:
        tabs = [t for t in _tabs.values() if t.pane is pane]
    for tab in tabs:
        try:
            tab.close()
        except Exception as e:
            _log(f'[browser-agent-tab] browser-close cleanup failed: {type(e).__name__}', flush=True)


def get_tab(sid: str) -> AgentTab | None:
    with _lock:
        return _tabs.get(sid)


def route(operation: str, data: dict):
    """None for a browser session; a Flask response for an agent-tab handle."""
    from flask import jsonify
    sid = data.get('session_id')
    if not isinstance(sid, str) or not sid.startswith('agent-tab-'):
        return None
    tab = get_tab(sid)
    if tab is None or (operation != 'stop' and not tab.running()):
        if tab is not None and tab.pane.get('status') != 'running':
            browser_closed(tab.pane)
        body, status = _br()._read_error('unknown_session', 'unknown or stopped agent tab', 404)
        return jsonify(body), status
    br = _br()
    try:
        if operation == 'stop':
            tab.close()
            return jsonify({'ok': True})
        if tab.control:
            return jsonify({'error': 'use the guarded browser controls for this agent tab'}), 403
        if operation == 'input':
            tab.input(data)
            return jsonify({'ok': True})
        selector = data.get('selector')
        if selector is not None and not isinstance(selector, str):
            return jsonify(br._read_error('bad_request', 'selector must be a string', 400)[0]), 400
        expression = br._READ_JS_TEMPLATE.replace('__SEL__', json.dumps(selector)).replace(
            '__CAP__', json.dumps(br._JS_SAFETY_CHAR_CAP))
        expression = '(() => {const value = (' + expression.strip().rstrip(';') + '); value.url = location.href; return value;})()'
        ok, value = tab.evaluate(expression)
        if not ok:
            body, status = br._read_error('cdp_error', str(value), 502)
        elif isinstance(value, dict) and br._is_clayrune_own_origin(value.get('url') or tab.url):
            body, status = br._read_error('own_origin_blocked', "the browser pane may not read Clayrune's own origin", 403)
        else:
            final_url = (value.get('url') or tab.url) if isinstance(value, dict) else tab.url
            body, status = br._build_read_envelope(final_url, value)
        _log(f'[browser-agent-tab] read handle={sid} project={tab.project_id} status={status}', flush=True)
        return jsonify(body), status
    except PermissionError as e:
        return jsonify({'error': str(e)}), 403
    except (KeyError, ValueError, TypeError) as e:
        if operation == 'read':
            body, status = br._read_error('cdp_error', 'unexpected agent tab read result', 502)
            return jsonify(body), status
        return jsonify({'error': f'bad input payload: {e}'}), 400
    except Exception as e:
        _log(f'[browser-agent-tab] {operation} failed: {type(e).__name__}', flush=True)
        if operation == 'read':
            body, status = br._read_error('cdp_error', 'agent tab read failed', 502)
            return jsonify(body), status
        return jsonify({'error': 'agent tab command failed'}), 502
