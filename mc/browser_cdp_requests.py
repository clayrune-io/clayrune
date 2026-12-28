"""Request/reply calls on the pane reader's existing CDP session."""
from __future__ import annotations

import json
from concurrent.futures import Future
from contextlib import nullcontext
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, Callable

from mc import browser_first_load, browser_operate, browser_session_grant
from mc.browser_control_lease import Lease

class TargetChanged(RuntimeError):
    """The requested tab stopped being the pane's active input target."""


class DispatchedTargetChanged(TargetChanged):
    """The target changed after the command was sent to Chromium."""

    def __init__(self, method: str, detail: str, result: dict[str, Any] | None = None):
        super().__init__(detail)
        self.method = method
        self.result = result


class DocumentChanged(RuntimeError):
    """The target committed a different main-frame document."""


class AddressBlocked(RuntimeError):
    """The queued command no longer has approval for the current page."""


def visible_target(session: dict[str, Any], expected: str | None = None) -> str:
    target = session.get('active_target_id')
    if not target or (expected is not None and expected != target):
        raise TargetChanged('The visible browser tab changed or is still opening. Try again on the visible tab.')
    return target


@dataclass
class _Request:
    target_id: str
    method: str
    params: dict[str, Any]
    deadline: float
    require_active: bool
    document_id: str | None = None
    lease: Lease | None = None
    frame_session: str | None = None
    reply: Future[dict[str, Any]] = field(default_factory=Future)


class PanePage:
    def __init__(self, session: dict[str, Any], target_id: str, *, require_active: bool = True,
                 document_id: str | None = None, lease: Lease | None = None,
                 frame_session: str | None = None):
        self.session = session
        self.target_id = target_id

        self.require_active = require_active
        self.document_id = document_id
        self.lease = lease
        # A cross-site iframe's own CDP session, inside this tab.
        self.frame_session = frame_session

    def for_document(self, document_id: str, *, allow_inactive: bool = False) -> PanePage:
        return PanePage(self.session, self.target_id, require_active=self.require_active and not allow_inactive,
                        document_id=document_id, lease=self.lease)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self._call(method, params)
        if method == 'Page.captureScreenshot' and params and params.get('captureBeyondViewport'):
            # Sample Chromium's viewport before returning the capture to the
            # route. Its temporary surface resize can leave pinch pan shifted.
            result['viewport_after_capture'] = self._call('Page.getLayoutMetrics')
        return result

    def _call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.session.get('status') != 'running':
            raise TargetChanged('the browser session stopped')
        timeout = 8
        pending = _Request(self.target_id, method, params or {}, monotonic() + timeout,
                           self.require_active, document_id=self.document_id, lease=self.lease,
                           frame_session=self.frame_session)
        self.session['cmd_queue'].put(('_page_call', {'request': pending}))
        try:
            return pending.reply.result(timeout=timeout)
        except TimeoutError:
            pending.reply.cancel()
            raise


class ReaderRequests:
    """Own CDP ids and pending replies on the single sender/reader thread."""
    def __init__(self, session: dict[str, Any], active_sid: Callable, guard_ua: Callable):
        self.session = session
        self.active_sid = active_sid
        self.guard_ua = guard_ua
        self.pending: dict[int, _Request] = {}

    def sender(self, ws, next_id: Callable[[], int]):
        def send(method, params=None, session_id=None):
            msg = {'id': next_id(), 'method': method, 'params': params or {}}
            if session_id:
                msg['sessionId'] = session_id
            elif method == 'Network.setUserAgentOverride':
                self.guard_ua(self.session, params)
            # Dashboard input can reach Chromium while a capture is pending.
            if method.startswith('Input.') or method == 'Emulation.setPageScaleFactor':
                self.session['viewport_input_revision'] = self.session.get('viewport_input_revision', 0) + 1
            ws.send(json.dumps(msg))
            browser_first_load.sent(self.session, method, session_id)
            return msg['id']
        return send

    def expire(self, rearm: Callable[[str | None], None]):
        capture = None
        now = monotonic()
        for msg_id, expired in list(self.pending.items()):
            if expired.deadline <= now:
                del self.pending[msg_id]
                expired.reply.set_exception(TimeoutError(expired.method))
                if (expired.method == 'Page.captureScreenshot'
                        and expired.target_id == self.session.get('active_target_id')):
                    capture = expired
        if capture is not None:
            self._maybe_rearm_capture(capture, rearm)

    def dispatch(self, pending: _Request, send: Callable):
        if not pending.reply.set_running_or_notify_cancel():
            return
        try:
            if pending.deadline <= monotonic():
                raise TimeoutError(pending.method)
            if self._target_changed(pending):
                raise TargetChanged('the browser tab changed')
            tab = self.session['tabs'][pending.target_id]
            if (pending.document_id is not None and tab.get('loader_id') is not None
                    and pending.document_id != tab['loader_id']):
                raise DocumentChanged('the browser document changed')
            sid = tab.get('session_id')
            if sid is None and pending.target_id != self.session.get('root_target_id'):
                raise TargetChanged('the browser tab has no attached page connection')
            lease = pending.lease
            with browser_operate.lock if lease else nullcontext():
                if lease:
                    lease.require_current()
                    if (isinstance(lease.grant, browser_session_grant.SessionGrant)
                            and (pending.method.startswith('Input.') or pending.method == 'Runtime.evaluate')
                            and not lease.allows(tab.get('url', ''))):
                        raise AddressBlocked('The current page is outside this chat’s approved IP addresses.')
                msg_id = send(pending.method, pending.params, session_id=pending.frame_session or sid)
        except Exception as exc:
            pending.reply.set_exception(exc)
        else:
            self.pending[msg_id] = pending

    def _target_changed(self, pending: _Request) -> bool:
        return (pending.target_id not in self.session.get('tabs', {})
                or (pending.require_active and self.session.get('active_target_id') != pending.target_id))

    def resolve(self, msg: dict[str, Any], rearm: Callable[[str | None], None] | None = None) -> bool:
        pending = self.pending.pop(msg.get('id', -1), None)
        if pending is None:
            return False
        if pending.deadline <= monotonic():
            pending.reply.set_exception(TimeoutError(pending.method))
        elif self._target_changed(pending):
            pending.reply.set_exception(DispatchedTargetChanged(
                pending.method, 'the browser tab changed', msg.get('result')))
        elif 'error' in msg:
            pending.reply.set_exception(RuntimeError(str(msg['error'].get('message') or 'CDP error')))
        else:
            pending.reply.set_result(msg.get('result') or {})
        self._maybe_rearm_capture(pending, rearm)
        return True

    def _maybe_rearm_capture(self, pending: _Request, rearm: Callable[[str | None], None] | None) -> None:
        if (pending.method == 'Page.captureScreenshot' and rearm is not None
                and pending.target_id == self.session.get('active_target_id')
                and not self._target_changed(pending)
                and not self.capturing() and not self.session.get('screencast_paused')):
            rearm(self.active_sid(self.session))

    def capturing(self) -> bool:
        # Chromium temporarily resizes its surface when applying a screenshot
        # clip. Don't publish those frames or let viewport healing race it.
        return any(call.method == 'Page.captureScreenshot' and call.deadline > monotonic()
                   and call.target_id == self.session.get('active_target_id')
                   for call in self.pending.values())

    def close(self):
        for pending in self.pending.values():
            pending.reply.set_exception(DispatchedTargetChanged(pending.method, 'the browser session stopped'))
        self.pending.clear()
