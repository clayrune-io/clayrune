"""Request-stage document policy on the pane's existing Chromium auto-attacher."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from threading import Event
from time import monotonic
from typing import Any

from mc import browser_agent_read as policy, browser_operate, browser_session_grant
from mc import browser_lease_network as network
from mc.browser_action_outcome import DocumentOutcomes, hostname
from mc.core import _log

IDLE_SECONDS = 120
_SETUP_SECONDS = 3.0
_CLOSE_RETRY_SECONDS = 0.5


class LeaseEnded(RuntimeError):
    pass


ControlGrant = browser_operate.Grant | browser_session_grant.SessionGrant


@dataclass(eq=False)
class Lease:
    marker: str
    profile: str
    domains: tuple[str, ...]
    grant: ControlGrant | None = None
    ready: Event = field(default_factory=Event)
    deadline: float = field(init=False)
    root: str | None = None
    stopped: bool = False
    refused: tuple[int, str] = (0, '')
    remote_frames: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self.touch()

    def touch(self):
        self.deadline = monotonic() + IDLE_SECONDS

    def alive(self) -> bool:
        return (not self.stopped and monotonic() < self.deadline
                and self.grant is not None and self.grant.current())

    def require_current(self) -> None:
        if not self.alive():
            raise LeaseEnded('the browser control lease ended')

    def revoke(self) -> None:
        with browser_operate.lock:
            self.stopped = True
            self.ready.set()

    def allows(self, url: str) -> bool:
        if isinstance(self.grant, browser_session_grant.SessionGrant):
            return self.grant.allows(url)
        from mc.blueprints.browser_routes import _is_clayrune_own_origin
        return policy.url_allowed(url, list(self.domains)) and not _is_clayrune_own_origin(url)

    def refuse(self, url: str):
        self.refused = self.refused[0] + 1, url
        session_grant = isinstance(self.grant, browser_session_grant.SessionGrant)
        host = ((browser_session_grant.url_ip(url) or '-') if session_grant
                else (policy.url_host(url) or '(non-HTTPS)'))
        suffix = ' grant=session' if session_grant else ''
        _log(f'[browser] lease profile={self.profile} host={host} outcome=document_blocked{suffix}',
             flush=True)

    def literal_hosts(self) -> tuple[str, ...]:
        if isinstance(self.grant, browser_session_grant.SessionGrant):
            return tuple(browser_session_grant.url_host(ip) for ip in self.grant.hosts)
        return ()


@dataclass
class _Target:
    lease: Lease
    target_id: str
    sid: str
    kind: str
    waiting: bool
    popup: bool = False
    setup_deadline: float = field(default_factory=lambda: monotonic() + _SETUP_SECONDS)
    close_after: float = 0.0
    frame_ids: set[str] = field(default_factory=set)
    children_confirmed: bool = False
    network_confirmed: bool = False
    bypass_confirmed: bool = False
    cache_confirmed: bool = False
    fetch_confirmed: bool = False
    resume_sent: bool = False
    armed: bool = False


class DocumentGuard:
    """Use the browser-wide wait already protecting the first popup request.

    Browser targets are attributed by their creation marker or opener. Remote
    frames are attributed by the actual parent CDP session. The normal UA
    auto-attach flow remains responsible for all other targets.
    """

    def __init__(self, pane: dict[str, Any], ws: Any):
        self.pane = pane
        self.ws = ws
        self.targets: dict[str, _Target] = {}
        self.by_id: dict[str, _Target] = {}
        self.pending: dict[int, tuple[str, _Target]] = {}
        self.ids = itertools.count(100)
        self.outcomes = DocumentOutcomes(pane)
        self.documents = network.Documents(self._send, self.outcomes.refused)
        self.next_tick = 0.0

    def _send(self, method, params, sid=None, pending=None):
        request_id = next(self.ids)
        msg = {'id': request_id, 'method': method, 'params': params}
        if sid:
            msg['sessionId'] = sid
        if pending:
            self.pending[request_id] = pending
        self.ws.send(json.dumps(msg))
        return request_id

    def match(self, msg: dict[str, Any]) -> tuple[Lease, bool] | None:
        p = msg['params']
        info = p['targetInfo']
        if info['type'] not in ('page', 'iframe'):
            return None
        lease = self.pane.get('control_lease_markers', {}).get(info.get('url'))
        if lease is not None:
            return lease, True
        parent = self.targets.get(msg.get('sessionId', ''))
        opener = self.by_id.get(info.get('openerId') or info.get('openerFrameId') or '')
        related = parent or opener
        return (related.lease, False) if related else None

    def attached(self, msg: dict[str, Any], lease: Lease, is_root: bool):
        p = msg['params']
        info = p['targetInfo']
        kind = info['type']
        target = _Target(lease, info['targetId'], p['sessionId'], kind,
                         p.get('waitingForDebugger', False), popup=kind == 'page' and not is_root)
        self._own_frame(target, target.target_id)
        self.targets[target.sid] = self.by_id[target.target_id] = target
        if kind == 'page' and isinstance(lease.grant, browser_session_grant.SessionGrant):
            self.pane.setdefault('chat_grant_targets', set()).add(target.target_id)
        if is_root:
            lease.root = target.target_id
        self.outcomes.watch(msg, lease_root=lease.root or target.target_id,
                            private=isinstance(lease.grant, browser_session_grant.SessionGrant))
        if lease.stopped or (not is_root and not target.waiting):
            # The blank root has no network or scripts before the first command.
            # A child already running has no equivalent startup guarantee.
            self._stop(lease)
            return
        # A service worker can serve a document before Fetch sees its request.
        # Chromium applies the bypass only for enabled Network handlers. These
        # commands set browser-side state before falling through to the renderer.
        self._send('Target.setAutoAttach', {
            'autoAttach': True, 'waitForDebuggerOnStart': True, 'flatten': True,
        }, target.sid, pending=('children', target))
        self._send('Network.enable', {}, target.sid, pending=('network', target))
        self._send('Network.setBypassServiceWorker', {'bypass': True}, target.sid,
                   pending=('bypass', target))
        self._send('Network.setCacheDisabled', {'cacheDisabled': True}, target.sid,
                   pending=('cache', target))
        self._send('Fetch.enable', {'patterns': network.RESOURCE_PATTERNS}, target.sid,
                   pending=('enable', target))
        if kind == 'iframe':
            lease.remote_frames[target.target_id] = info.get('url', '')

    def _close(self, target: _Target):
        now = monotonic()
        if now < target.close_after:
            return
        target.close_after = now + _CLOSE_RETRY_SECONDS
        for request_id, (phase, owner) in tuple(self.pending.items()):
            if phase == 'close' and owner is target:
                self.pending.pop(request_id)
        self._send('Target.closeTarget', {'targetId': target.target_id}, pending=('close', target))

    def _stop(self, lease: Lease):
        lease.revoke()
        for target in tuple(self.by_id.values()):
            if target.lease is lease and target.kind == 'page':
                self._close(target)

    def stop_all(self):
        self.documents.clear()
        for lease in tuple(self.pane.get('control_lease_markers', {}).values()):
            lease.revoke()
        for target in tuple(self.by_id.values()):
            if target.kind == 'page':
                # The pane reader can still close these targets if the UA
                # guard has lost its own connection.
                self.pane['cmd_queue'].put(('_close_guarded_tab', {'target_id': target.target_id}))

    def _own_frame(self, target: _Target, frame_id: str):
        target.frame_ids.add(frame_id)
        self.pane.setdefault('control_download_frames', {})[frame_id] = target.target_id

    def tick(self):
        now = monotonic()
        if now < self.next_tick:
            return
        self.next_tick = now + _CLOSE_RETRY_SECONDS
        for target in tuple(self.by_id.values()):
            if not target.lease.alive():
                self._stop(target.lease)
            elif target.close_after:
                self._close(target)
            elif not target.armed and now >= target.setup_deadline:
                _log(f'[browser] lease profile={target.lease.profile} target={target.kind} '
                     'outcome=target_setup_timeout', flush=True)
                if target.popup and target.children_confirmed:
                    self.outcomes.expect_popup_close(target.sid, 'popup_closed')
                    self._close(target)
                else:
                    self._stop(target.lease)

    def _start_if_armed(self, target: _Target):
        if not (target.children_confirmed and target.network_confirmed and target.bypass_confirmed and target.cache_confirmed
                and target.fetch_confirmed):
            return
        if target.waiting and not target.resume_sent:
            target.resume_sent = True
            self._send('Runtime.runIfWaitingForDebugger', {}, target.sid, pending=('resume', target))
        elif not target.waiting:
            target.armed = True
            if target.lease.root == target.target_id:
                target.lease.ready.set()

    def event(self, msg: dict[str, Any]):
        if msg.get('id') in self.documents.pending:
            with browser_operate.lock:
                self.documents.event(msg, self._may_respond)
            return
        pending = self.pending.pop(msg.get('id', -1), None)
        if pending:
            phase, target = pending
            if phase == 'close':
                if 'error' in msg or not (msg.get('result') or {}).get('success'):
                    _log(f'[browser] lease profile={target.lease.profile} outcome=target_close_retry',
                         flush=True)
                return  # Only Target.targetDestroyed proves ownership ended.
            if target.lease.stopped or target.close_after or self.targets.get(target.sid) is not target:
                return
            if 'error' in msg:
                _log(f'[browser] lease profile={target.lease.profile} target={target.kind} '
                     f'phase={phase} outcome=cdp_failed', flush=True)
                if target.popup and phase != 'children':
                    self.outcomes.expect_popup_close(target.sid, 'popup_closed')
                    self._close(target)
                else:
                    self._stop(target.lease)
                return
            if phase == 'children':
                target.children_confirmed = True
            elif phase == 'network':
                target.network_confirmed = True
            elif phase == 'bypass':
                target.bypass_confirmed = True
            elif phase == 'cache':
                target.cache_confirmed = True
            elif phase == 'enable':
                target.fetch_confirmed = True
            elif phase == 'resume':
                target.waiting = False
            with browser_operate.lock:
                if not target.lease.alive():
                    self._stop(target.lease)
                else:
                    self._start_if_armed(target)
            return

        method = msg.get('method')
        params = msg.get('params') or {}
        if method == 'Target.detachedFromTarget':
            target = self.targets.pop(params.get('sessionId', ''), None)
            if target is not None:
                self.documents.forget(target.sid)
                if self.by_id.get(target.target_id) is target:
                    # A close sends detach before destruction. A stray detach
                    # must stop execution while retaining the owned target id.
                    if not target.close_after:
                        if target.popup and target.lease.alive():
                            self.outcomes.expect_popup_close(target.sid, 'popup_ended_lease')
                        self._stop(target.lease)
            self.outcomes.event(msg)
            return

        self.outcomes.event(msg)
        if method == 'Target.targetDestroyed':
            target = self.by_id.pop(params.get('targetId', ''), None)
            if target:
                self.targets.pop(target.sid, None)
                self.documents.forget(target.sid)
                target.lease.remote_frames.pop(target.target_id, None)
                frames = self.pane.get('control_download_frames', {})
                for frame_id in target.frame_ids:
                    if frames.get(frame_id) == target.target_id:
                        frames.pop(frame_id)
                for request_id, (_, owner) in tuple(self.pending.items()):
                    if owner is target:
                        self.pending.pop(request_id)
                if target.target_id == target.lease.root:
                    self._stop(target.lease)
                    from mc.browser_agent_tabs import control_destroyed
                    control_destroyed(self.pane, target.target_id)
            return

        if method == 'Target.targetInfoChanged':
            info = params.get('targetInfo') or {}
            target = self.by_id.get(info.get('targetId', ''))
            if target and target.kind == 'iframe':
                target.lease.remote_frames[target.target_id] = info.get('url', '')
            elif target and target.popup:
                url = info.get('url', '')
                if url and url != 'about:blank' and not target.lease.allows(url):
                    if not target.close_after:
                        target.lease.refuse(url)
                        self.outcomes.expect_popup_close(target.sid, 'popup_blocked', url)
                    self._close(target)
            return

        if method != 'Fetch.requestPaused':
            return
        target = self.targets.get(msg.get('sessionId', ''))
        if target is None:
            return
        if frame_id := params.get('frameId'):
            self._own_frame(target, frame_id)
        url = params['request']['url']
        reply = {'requestId': params['requestId']}
        with browser_operate.lock:
            if not target.close_after and target.lease.alive() and target.lease.allows(url):
                if 'responseStatusCode' in params or 'responseErrorReason' in params:
                    self.documents.start(params, target.lease.domains, target.sid, target.lease.marker,
                                         literal_hosts=target.lease.literal_hosts())
                else:
                    self._send('Fetch.continueRequest', reply, target.sid)
                return
            if params.get('resourceType') == 'Document':
                target.lease.refuse(url)
                if target.popup:
                    if not target.lease.allows(url):
                        self.outcomes.expect_popup_close(target.sid, 'popup_blocked', url)
                    self._close(target)
                else:
                    self.outcomes.refused(target.sid, hostname(url), params.get('networkId'))
            self._send('Fetch.failRequest', {**reply, 'errorReason': 'Aborted'}, target.sid)

    def _may_respond(self, sid: str) -> bool:
        target = self.targets.get(sid)
        return target is not None and not target.close_after and target.lease.alive()
