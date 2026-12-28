"""Network and download policy for an unattended Chromium document."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Callable

from mc.browser_action_outcome import hostname

RESOURCE_PATTERNS = [{'requestStage': 'Request'},
                     {'resourceType': 'Document', 'requestStage': 'Response'}]
_BODY_LIMIT = 16 * 1024 * 1024
_READ_SIZE = 64 * 1024
_LEASE_BYTES = 24 * 1024 * 1024
_PROCESS_BYTES = 64 * 1024 * 1024
_LEASE_RESPONSES = 4
_PROCESS_RESPONSES = 16


def owns_download(session: dict[str, Any], event: dict[str, Any]) -> bool:
    frame = event.get('frameId')
    return (frame in session.get('control_download_frames', {})
            or session.get('page_disposition', {}).get(frame) in ('agent-control', 'agent-popup'))


def _document_policy(domains: tuple[str, ...], literal_hosts: tuple[str, ...] = ()) -> str:
    if literal_hosts:
        resources = ' '.join(f'{scheme}://{host}:*'
                             for host in literal_hosts for scheme in ('http', 'https'))
        # Chromium may ignore bracketed IPv6 CSP sources. Same-origin
        # requests still go through the literal-IP Fetch policy.
        resources = f"'self' {resources}"
        connections = resources
    else:
        resources = ' '.join(f'https://{domain}:* https://*.{domain}:*' for domain in domains)
        wss = ' '.join(f'wss://{domain}:* wss://*.{domain}:*' for domain in domains)
        connections = f'{resources} {wss}'
    return (f'connect-src {connections}; img-src {resources} data: blob:; '
            "worker-src 'none'; object-src 'none'; "
            'sandbox allow-scripts allow-same-origin allow-forms allow-popups allow-modals')


@dataclass
class _Response:
    lease: str
    sid: str
    params: dict[str, Any]
    host: str | None
    network_id: str | None
    handle: str | None = None
    body: bytearray = field(default_factory=bytearray)


@dataclass
class _Usage:
    count: int = 0
    size: int = 0


class _Budget:
    """Share limits across guards, including every frame in each lease."""

    def __init__(self):
        self.lock = Lock()
        self.leases: dict[str, _Usage] = {}
        self.process = _Usage()

    def reserve(self, lease: str) -> bool:
        with self.lock:
            if self.process.count >= _PROCESS_RESPONSES:
                return False
            usage = self.leases.setdefault(lease, _Usage())
            if usage.count >= _LEASE_RESPONSES:
                return False
            usage.count += 1
            self.process.count += 1
            return True

    def append(self, response: _Response, data: bytes) -> bool:
        size = len(data)
        with self.lock:
            usage = self.leases[response.lease]
            if (len(response.body) + size > _BODY_LIMIT or usage.size + size > _LEASE_BYTES
                    or self.process.size + size > _PROCESS_BYTES):
                return False
            response.body.extend(data)
            usage.size += size
            self.process.size += size
            return True

    def release(self, response: _Response) -> None:
        size = len(response.body)
        response.body.clear()
        with self.lock:
            usage = self.leases[response.lease]
            usage.count -= 1
            usage.size -= size
            self.process.count -= 1
            self.process.size -= size
            if usage.count == 0:
                del self.leases[response.lease]


_budget = _Budget()


class Documents:
    """Build a new response so Chromium parses the added policy.

    A header-only override keeps the old response's parsed security metadata.
    Read bounded chunks on the guard's existing CDP loop and supply the body so
    Chromium builds a fresh response. A failed read aborts the navigation.
    """

    def __init__(self, send: Callable[..., int],
                 refused: Callable[[str, str | None, str | None], None] | None = None):
        self.send = send
        self.refused = refused
        self.pending: dict[int, _Response] = {}

    def start(self, event: dict[str, Any], domains: tuple[str, ...], sid: str, lease: str,
              *, literal_hosts: tuple[str, ...] = ()) -> None:
        request = {'requestId': event['requestId']}
        host = hostname(event.get('request', {}).get('url', ''))
        network_id = event.get('networkId')
        code = event.get('responseStatusCode')
        headers: list[dict[str, str]] = list(event.get('responseHeaders') or ())
        is_attachment = any(h['name'].lower() == 'content-disposition'
                            and h['value'].split(';', 1)[0].strip().lower() == 'attachment'
                            for h in headers)
        is_redirect = code in (301, 302, 303, 307, 308) and any(
            h['name'].lower() == 'location' and h['value'].strip() for h in headers)
        if is_attachment or code == 304:
            self._abort(sid, request['requestId'], host, network_id)
        elif event.get('responseErrorReason') or code in (204, 205) or is_redirect:
            self.send('Fetch.continueResponse', request, sid)
        elif _budget.reserve(lease):
            headers = [h for h in headers if h['name'].lower() not in (
                'content-encoding', 'content-length', 'transfer-encoding')]
            headers.append({'name': 'Content-Security-Policy',
                            'value': _document_policy(domains, literal_hosts)})
            response = _Response(lease, sid, {**request, 'responseCode': code, 'responseHeaders': headers},
                                 host, network_id)
            try:
                msg_id = self.send('Fetch.takeResponseBodyAsStream', request, sid)
                self.pending[msg_id] = response
            except Exception:
                _budget.release(response)
                raise
        else:
            self._abort(sid, request['requestId'], host, network_id)

    def event(self, msg: dict[str, Any], current: Callable[[str], bool]) -> bool:
        response = self.pending.pop(msg.get('id', -1), None)
        if response is None:
            return False
        next_id = None
        try:
            next_id = self._advance(response, msg, current)
            if next_id is not None:
                self.pending[next_id] = response
        finally:
            if next_id is None:
                _budget.release(response)
        return True

    def _advance(self, response: _Response, msg: dict[str, Any], current: Callable[[str], bool]) -> int | None:
        result = msg.get('result') or {}
        request_id = response.params['requestId']
        if response.handle is None:
            response.handle = result.get('stream')
        if 'error' in msg or response.handle is None or not current(response.sid):
            self._close(response)
            self._abort(response.sid, request_id, response.host, response.network_id)
            return None
        data = result.get('data', '')
        try:
            if not isinstance(data, str) or len(data) > 2 * _READ_SIZE:
                raise ValueError('invalid CDP document chunk')
            chunk = base64.b64decode(data, validate=True) if result.get('base64Encoded') else data.encode('utf-8')
        except ValueError:
            self._close(response)
            self._abort(response.sid, request_id, response.host, response.network_id)
            return None
        if not _budget.append(response, chunk):
            self._close(response)
            self._abort(response.sid, request_id, response.host, response.network_id)
        elif result.get('eof'):
            self._close(response)
            body = base64.b64encode(response.body).decode('ascii')
            self.send('Fetch.fulfillRequest', {**response.params, 'body': body}, response.sid)
        else:
            return self.send('IO.read', {'handle': response.handle, 'size': _READ_SIZE}, response.sid)
        return None

    def _close(self, response: _Response) -> None:
        if response.handle:
            self.send('IO.close', {'handle': response.handle}, response.sid)

    def _abort(self, sid: str, request_id: str, host: str | None, network_id: str | None) -> None:
        self.send('Fetch.failRequest', {'requestId': request_id, 'errorReason': 'Aborted'}, sid)
        if self.refused:
            self.refused(sid, host, network_id)

    def forget(self, sid: str) -> None:
        for msg_id, response in tuple(self.pending.items()):
            if response.sid == sid:
                self.pending.pop(msg_id, None)
                _budget.release(response)

    def clear(self) -> None:
        for response in self.pending.values():
            _budget.release(response)
        self.pending.clear()
