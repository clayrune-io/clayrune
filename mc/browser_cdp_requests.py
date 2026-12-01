"""Request/reply calls on the pane reader's existing CDP session."""
from __future__ import annotations

import json
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, Callable

PageEventHandler = Callable[[str, dict[str, Any], Callable], None]


class TargetChanged(RuntimeError):
    """The requested tab stopped being the pane's active input target."""


@dataclass
class _Request:
    target_id: str
    method: str
    params: dict[str, Any]
    deadline: float
    reply: Future[dict[str, Any]] = field(default_factory=Future)


class PanePage:
    def __init__(self, session: dict[str, Any], target_id: str):
        self.session = session
        self.target_id = target_id

    @contextmanager
    def events(self, handler: PageEventHandler):
        listeners = self.session.setdefault('page_control_events', {})
        listeners[self.target_id] = handler
        try:
            yield
        finally:
            listeners.pop(self.target_id, None)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.session.get('status') != 'running':
            raise TargetChanged('the browser session stopped')
        timeout = 8
        pending = _Request(self.target_id, method, params or {}, monotonic() + timeout)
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
            if self.session.get('active_target_id') != pending.target_id:
                raise TargetChanged('the active browser tab changed')
            msg_id = send(pending.method, pending.params, session_id=self.active_sid(self.session))
        except Exception as exc:
            pending.reply.set_exception(exc)
        else:
            self.pending[msg_id] = pending

    def resolve(self, msg: dict[str, Any]) -> bool:
        pending = self.pending.pop(msg.get('id', -1), None)
        if pending is None:
            return False
        if self.session.get('active_target_id') != pending.target_id:
            pending.reply.set_exception(TargetChanged('the active browser tab changed'))
        elif 'error' in msg:
            pending.reply.set_exception(RuntimeError(str(msg['error'].get('message') or 'CDP error')))
        else:
            pending.reply.set_result(msg.get('result') or {})
        return True

    def page_event(self, msg: dict[str, Any], send: Callable):
        listeners = self.session.get('page_control_events')
        if not listeners or not str(msg.get('method', '')).startswith('Page.'):
            return
        flat_id = msg.get('sessionId')
        for target_id, handler in tuple(listeners.items()):
            tab = self.session.get('tabs', {}).get(target_id)
            if tab is not None and tab.get('session_id') == flat_id:
                handler(msg['method'], msg['params'],
                        lambda method: send(method, session_id=flat_id))
                break

    def capturing(self) -> bool:
        # Chromium temporarily resizes its surface when applying a screenshot
        # clip. Don't publish those frames or let viewport healing race it.
        return any(call.method == 'Page.captureScreenshot' and call.deadline > monotonic()
                   for call in self.pending.values())

    def close(self):
        for pending in self.pending.values():
            pending.reply.set_exception(TargetChanged('the browser session stopped'))
        self.pending.clear()
