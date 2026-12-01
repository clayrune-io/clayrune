"""Request/reply calls on the pane reader's existing CDP session."""
from __future__ import annotations

import json
from concurrent.futures import Future
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, Callable

class TargetChanged(RuntimeError):
    """The requested tab stopped being the pane's active input target."""


@dataclass
class _Request:
    target_id: str
    method: str
    params: dict[str, Any]
    deadline: float
    require_active: bool
    reply: Future[dict[str, Any]] = field(default_factory=Future)


class PanePage:
    def __init__(self, session: dict[str, Any], target_id: str, *, require_active: bool = True):
        self.session = session
        self.target_id = target_id

        self.require_active = require_active

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.session.get('status') != 'running':
            raise TargetChanged('the browser session stopped')
        timeout = 8
        pending = _Request(self.target_id, method, params or {}, monotonic() + timeout,
                           self.require_active)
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
            ws.send(json.dumps(msg))
            return msg['id']
        return send

    def dispatch(self, pending: _Request, send: Callable):
        for msg_id, expired in list(self.pending.items()):
            if expired.deadline <= monotonic():
                del self.pending[msg_id]
                expired.reply.set_exception(TimeoutError(expired.method))
        if not pending.reply.set_running_or_notify_cancel():
            return
        try:
            if pending.deadline <= monotonic():
                raise TimeoutError(pending.method)
            if self._target_changed(pending):
                raise TargetChanged('the browser tab changed')
            sid = (self.active_sid(self.session) if pending.require_active else
                   self.session['tabs'][pending.target_id]['session_id'])
            msg_id = send(pending.method, pending.params, session_id=sid)
        except Exception as exc:
            pending.reply.set_exception(exc)
        else:
            self.pending[msg_id] = pending

    def _target_changed(self, pending: _Request) -> bool:
        if pending.require_active:
            return self.session.get('active_target_id') != pending.target_id
        return pending.target_id not in self.session.get('tabs', {})

    def resolve(self, msg: dict[str, Any], rearm: Callable[[str | None], None] | None = None) -> bool:
        pending = self.pending.pop(msg.get('id', -1), None)
        if pending is None:
            return False
        if self._target_changed(pending):
            pending.reply.set_exception(TargetChanged('the browser tab changed'))
        elif 'error' in msg:
            pending.reply.set_exception(RuntimeError(str(msg['error'].get('message') or 'CDP error')))
        else:
            pending.reply.set_result(msg.get('result') or {})
        if (pending.method == 'Page.captureScreenshot' and rearm is not None
                and pending.target_id == self.session.get('active_target_id')
                and not self.capturing() and not self.session.get('screencast_paused')):
            rearm(self.active_sid(self.session))
        return True

    def capturing(self) -> bool:
        # Chromium temporarily resizes its surface when applying a screenshot
        # clip. Don't publish those frames or let viewport healing race it.
        return any(call.method == 'Page.captureScreenshot' and call.deadline > monotonic()
                   and call.target_id == self.session.get('active_target_id')
                   for call in self.pending.values())

    def close(self):
        for pending in self.pending.values():
            pending.reply.set_exception(TargetChanged('the browser session stopped'))
        self.pending.clear()
