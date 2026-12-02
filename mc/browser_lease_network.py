"""Network and download policy for an unattended Chromium document."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Callable

RESOURCE_PATTERNS = [{'requestStage': 'Request'},
                     {'resourceType': 'Document', 'requestStage': 'Response'}]
_BODY_LIMIT = 16 * 1024 * 1024
_READ_SIZE = 64 * 1024


def owns_download(session: dict[str, Any], event: dict[str, Any]) -> bool:
    frame = event.get('frameId')
    return (frame in session.get('control_download_frames', {})
            or session.get('page_disposition', {}).get(frame) in ('agent-control', 'agent-popup'))


def _document_policy(domains: tuple[str, ...]) -> str:
    https = ' '.join(f'https://{domain}:* https://*.{domain}:*' for domain in domains)
    wss = ' '.join(f'wss://{domain}:* wss://*.{domain}:*' for domain in domains)
    return (f'connect-src {https} {wss}; img-src {https} data: blob:; '
            "worker-src 'none'; object-src 'none'; "
            'sandbox allow-scripts allow-same-origin allow-forms allow-popups allow-modals')


@dataclass
class _Response:
    sid: str
    params: dict[str, Any]
    handle: str | None = None
    body: bytearray = field(default_factory=bytearray)


class Documents:
    """Build a new response so Chromium parses the added policy.

    A header-only override keeps the old response's parsed security metadata.
    Read bounded chunks on the guard's existing CDP loop and supply the body so
    Chromium builds a fresh response. A failed read aborts the navigation.
    """

    def __init__(self, send: Callable[..., int]):
        self.send = send
        self.pending: dict[int, _Response] = {}

    def start(self, event: dict[str, Any], domains: tuple[str, ...], sid: str) -> None:
        request = {'requestId': event['requestId']}
        code = event.get('responseStatusCode')
        headers: list[dict[str, str]] = list(event.get('responseHeaders') or ())
        is_attachment = any(h['name'].lower() == 'content-disposition'
                            and h['value'].split(';', 1)[0].strip().lower() == 'attachment'
                            for h in headers)
        is_redirect = code in (301, 302, 303, 307, 308) and any(
            h['name'].lower() == 'location' and h['value'].strip() for h in headers)
        if is_attachment or code == 304:
            self._abort(sid, request['requestId'])
        elif event.get('responseErrorReason') or code in (204, 205) or is_redirect:
            self.send('Fetch.continueResponse', request, sid)
        else:
            headers = [h for h in headers if h['name'].lower() not in (
                'content-encoding', 'content-length', 'transfer-encoding')]
            headers.append({'name': 'Content-Security-Policy', 'value': _document_policy(domains)})
            response = _Response(sid, {**request, 'responseCode': code, 'responseHeaders': headers})
            msg_id = self.send('Fetch.takeResponseBodyAsStream', request, sid)
            self.pending[msg_id] = response

    def event(self, msg: dict[str, Any], current: Callable[[str], bool]) -> bool:
        response = self.pending.pop(msg.get('id', -1), None)
        if response is None:
            return False
        result = msg.get('result') or {}
        request_id = response.params['requestId']
        if response.handle is None:
            response.handle = result.get('stream')
        if 'error' in msg or response.handle is None or not current(response.sid):
            self._close(response)
            self._abort(response.sid, request_id)
            return True
        data = result.get('data', '')
        try:
            response.body.extend(base64.b64decode(data, validate=True) if result.get('base64Encoded')
                                 else data.encode('utf-8'))
        except (ValueError, AttributeError):
            self._close(response)
            self._abort(response.sid, request_id)
            return True
        if len(response.body) > _BODY_LIMIT:
            self._close(response)
            self._abort(response.sid, request_id)
        elif result.get('eof'):
            self._close(response)
            body = base64.b64encode(response.body).decode('ascii')
            self.send('Fetch.fulfillRequest', {**response.params, 'body': body}, response.sid)
        else:
            msg_id = self.send('IO.read', {'handle': response.handle, 'size': _READ_SIZE}, response.sid)
            self.pending[msg_id] = response
        return True

    def _close(self, response: _Response) -> None:
        if response.handle:
            self.send('IO.close', {'handle': response.handle}, response.sid)

    def _abort(self, sid: str, request_id: str) -> None:
        self.send('Fetch.failRequest', {'requestId': request_id, 'errorReason': 'Aborted'}, sid)

    def forget(self, sid: str) -> None:
        for msg_id, response in tuple(self.pending.items()):
            if response.sid == sid:
                self.pending.pop(msg_id, None)
