"""Request-stage document policy on the pane's existing Chromium auto-attacher."""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from threading import Event
from time import monotonic
from typing import Any

from mc import browser_agent_read as policy, browser_operate
from mc.core import _log

IDLE_SECONDS = 120
_RESOURCE_PATTERNS = [{'resourceType': 'Document', 'requestStage': 'Request'}]


@dataclass(eq=False)
class Lease:
    marker: str
    profile: str
    domains: tuple[str, ...]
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
        return (browser_operate.enabled() and not self.stopped and monotonic() < self.deadline
                and tuple(policy.get_operate_domains(self.profile)) == self.domains)

    def allows(self, url: str) -> bool:
        from mc.blueprints.browser_routes import _is_clayrune_own_origin
        return policy.url_allowed(url, list(self.domains)) and not _is_clayrune_own_origin(url)

    def refuse(self, url: str):
        self.refused = self.refused[0] + 1, url
        host = policy.url_host(url) or '(non-HTTPS)'
        _log(f'[browser] lease profile={self.profile} host={host} outcome=document_blocked',
             flush=True)


@dataclass
class _Target:
    lease: Lease
    target_id: str
    sid: str
    kind: str
    waiting: bool
    popup: bool = False
    closing: bool = False
    network_confirmed: bool = False
    bypass_confirmed: bool = False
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
        self.next_tick = 0.0

    def _send(self, method, params, sid=None, pending=None):
        request_id = next(self.ids)
        msg = {'id': request_id, 'method': method, 'params': params}
        if sid:
            msg['sessionId'] = sid
        if pending:
            self.pending[request_id] = pending
        self.ws.send(json.dumps(msg))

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
        self.targets[target.sid] = self.by_id[target.target_id] = target
        if is_root:
            lease.root = target.target_id
        if lease.stopped or (target.popup and not target.waiting):
            # Never send a resume without knowing Fetch has armed. A new
            # popup that Chromium did not pause cannot belong to a live lease.
            self._stop(lease)
            return
        # A service worker can serve a document before Fetch sees its request.
        # Chromium applies the bypass only for enabled Network handlers. These
        # commands set browser-side state before falling through to the renderer.
        # A held popup may have no renderer to reply until we resume it, so wait
        # for the browser's Fetch.enable reply before resuming that target.
        self._send('Network.enable', {}, target.sid, pending=('network', target))
        self._send('Network.setBypassServiceWorker', {'bypass': True}, target.sid,
                   pending=('bypass', target))
        self._send('Fetch.enable', {'patterns': _RESOURCE_PATTERNS}, target.sid,
                   pending=('enable', target))
        if kind == 'iframe':
            lease.remote_frames[target.target_id] = info.get('url', '')

    def _close(self, target: _Target):
        if not target.closing:
            target.closing = True
            self._send('Target.closeTarget', {'targetId': target.target_id})

    def _stop(self, lease: Lease):
        lease.stopped = True
        lease.ready.set()
        for target in tuple(self.by_id.values()):
            if target.lease is lease and target.kind == 'page':
                self._close(target)

    def stop_all(self):
        for lease in tuple(self.pane.get('control_lease_markers', {}).values()):
            lease.stopped = True
            lease.ready.set()
        for target in tuple(self.by_id.values()):
            if target.kind == 'page':
                # The pane reader can still close these targets if the UA
                # guard has lost its own connection.
                self.pane['cmd_queue'].put(('_close_tab', {'target_id': target.target_id}))

    def tick(self):
        now = monotonic()
        if now < self.next_tick:
            return
        self.next_tick = now + 0.5
        for lease in {target.lease for target in self.targets.values()}:
            if not lease.alive():
                self._stop(lease)

    def event(self, msg: dict[str, Any]):
        pending = self.pending.pop(msg.get('id', -1), None)
        if pending:
            phase, target = pending
            if target.lease.stopped or self.targets.get(target.sid) is not target:
                return
            if 'error' in msg:
                _log(f'[browser] lease profile={target.lease.profile} target={target.kind} '
                     f'phase={phase} outcome=cdp_failed', flush=True)
                self._stop(target.lease)
                return
            if phase == 'network':
                target.network_confirmed = True
            elif phase == 'bypass':
                target.bypass_confirmed = True
            elif phase == 'enable' and target.waiting:
                self._send('Runtime.runIfWaitingForDebugger', {}, target.sid,
                           pending=('resume', target))
            else:
                target.armed = True
            if (target.armed and target.network_confirmed and target.bypass_confirmed
                    and target.lease.root == target.target_id):
                target.lease.ready.set()
            return

        method = msg.get('method')
        params = msg.get('params') or {}
        if method == 'Target.detachedFromTarget':
            target = self.targets.pop(params.get('sessionId', ''), None)
            if target is not None:
                for request_id, (_, owner) in tuple(self.pending.items()):
                    if owner is target:
                        self.pending.pop(request_id)
                if self.by_id.get(target.target_id) is target:
                    self.by_id.pop(target.target_id)
                    target.lease.remote_frames.pop(target.target_id, None)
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
                    self._close(target)
            return

        if method != 'Fetch.requestPaused':
            return
        target = self.targets.get(msg.get('sessionId', ''))
        if target is None:
            return
        url = params['request']['url']
        reply = {'requestId': params['requestId']}
        if not target.closing and target.lease.alive() and target.lease.allows(url):
            self._send('Fetch.continueRequest', reply, target.sid)
        else:
            target.lease.refuse(url)
            self._send('Fetch.failRequest', {**reply, 'errorReason': 'Aborted'}, target.sid)
            if target.popup:
                self._close(target)
