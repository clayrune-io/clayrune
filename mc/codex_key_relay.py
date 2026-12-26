"""The key-billed Codex run's only way to OpenAI, so Codex never holds the key.

docs/CODEX_KEY_BILLING_SPEC.md section 4. Codex hands its whole environment to
the user's hooks and to the `notify` program, and 0.180.0 has no setting that
filters CODEX_API_KEY out of it. So the child is given a token that only works
here, and `openai_base_url` pinned to this loopback address. The relay checks
the token, puts the real key on the request and streams the answer back.

One `Lane` per run. Closing it refuses every further request and cuts the ones
under way, so a process that outlives its kill cannot go on spending; and when
the server dies the relay dies with it, so a run nobody meters cannot either.

Requests are passed on as they are. Only the model calls Codex makes on a key
run are let through, and nothing about a request or the key is ever logged.
"""
from __future__ import annotations

import json
import secrets as _random
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Iterator, List, Mapping, Optional, cast

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from mc.core import _log

UPSTREAM = 'https://api.openai.com/v1'
# (connect, silence between two pieces of an answer)
TIMEOUT_S = (15.0, 600.0)
MAX_BODY = 256 * 1024 * 1024
_PREFIX = '/v1'
_ALLOWED = {('GET', '/models'), ('POST', '/responses'), ('POST', '/responses/compact')}
_HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer',
        'transfer-encoding', 'upgrade', 'host', 'content-length', 'authorization', 'expect'}


class Lane:
    """One run's permission to use the key, until `close`."""

    def __init__(self, secret: str) -> None:
        self.token = 'clayrune-run-' + _random.token_urlsafe(32)
        self._secret = secret
        self._lock = threading.Lock()
        self._closed = False
        self._sockets: List[Any] = []
        self._http = _session(self)

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Refuse whatever comes next and cut what is under way. Safe to repeat."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._secret = ''
            socks, self._sockets = self._sockets, []
        with _lock:
            _lanes.pop(self.token, None)
        for s in socks:
            _cut(s)

    def _opened(self, sock: Any) -> None:
        with self._lock:
            if not self._closed:
                self._sockets.append(sock)
                return
        _cut(sock)
        raise ConnectionError('the run is over')

    def send(self, method: str, path: str, headers: Mapping[str, str],
             body: bytes) -> requests.Response:
        with self._lock:
            if self._closed:
                raise ConnectionError('the run is over')
            secret = self._secret

        def sign(r: Any) -> Any:        # as `auth`, so a ~/.netrc entry cannot replace it
            r.headers['Authorization'] = f'Bearer {secret}'
            return r
        return self._http.request(method, UPSTREAM + path, headers=dict(headers), data=body or None,
                                  auth=sign, stream=True, allow_redirects=False,
                                  timeout=TIMEOUT_S)


def _cut(sock: Any) -> None:
    """End a connection another thread may be blocked on."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass                            # already gone
    try:
        sock.close()
    except (OSError, ValueError):
        pass


def _pieces(raw: Any) -> Iterator[bytes]:
    """An answer's bytes as they arrive. `stream` alone holds back an answer that
    is not chunked until it has 64 KB of it, and Codex would sit in silence."""
    if getattr(raw, 'chunked', False) or not hasattr(raw, 'read1'):
        yield from raw.stream(65536, decode_content=False)
        return
    while piece := raw.read1(65536, decode_content=False):
        yield piece


def _session(lane: Lane) -> requests.Session:
    """A requests session that tells its lane about every socket it opens."""
    class Plain(HTTPConnection):
        def connect(self) -> None:
            super().connect()
            lane._opened(self.sock)

    class Tls(HTTPSConnection):
        def connect(self) -> None:
            super().connect()
            lane._opened(self.sock)

    class PlainPool(HTTPConnectionPool):
        ConnectionCls = cast(Any, Plain)

    class TlsPool(HTTPSConnectionPool):
        ConnectionCls = cast(Any, Tls)

    pools = {'http': PlainPool, 'https': TlsPool}

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *a: Any, **kw: Any) -> None:
            super().init_poolmanager(*a, **kw)
            self.poolmanager.pool_classes_by_scheme = pools

        def proxy_manager_for(self, proxy: str, **kw: Any) -> Any:
            manager = super().proxy_manager_for(proxy, **kw)
            manager.pool_classes_by_scheme = pools
            return manager

    s = requests.Session()
    s.headers.clear()                   # Codex's own headers, nothing of requests'
    s.mount('https://', Adapter())      # no retries: a repeat would be a second bill
    s.mount('http://', Adapter())
    return s


# ── the loopback server ──────────────────────────────────────────────────────

_lock = threading.Lock()
_lanes: Dict[str, Lane] = {}
_server: Optional['_Server'] = None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows address reuse would let another program take the same port.
    allow_reuse_address = False

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass                            # Codex went away; its run is settled elsewhere


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'Clayrune'
    sys_version = ''

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _refuse(self, status: int, message: str) -> None:
        data = json.dumps({'error': {'message': message, 'type': 'clayrune_relay'}}).encode()
        self.close_connection = True
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._pass_on('GET')

    def do_POST(self) -> None:
        self._pass_on('POST')

    def _pass_on(self, method: str) -> None:
        if self.headers.get('Upgrade'):
            # Codex answers 426 by using plain HTTP for the rest of the run.
            return self._refuse(426, 'WebSocket is not available here')
        scheme, _, token = (self.headers.get('Authorization') or '').partition(' ')
        with _lock:
            lane = _lanes.get(token.strip()) if scheme.lower() == 'bearer' else None
        if lane is None:
            return self._refuse(403, 'this run may not use the OpenAI API key')
        path, _, query = self.path.partition('?')
        if not path.startswith(_PREFIX) or (method, path[len(_PREFIX):]) not in _ALLOWED:
            return self._refuse(404, 'not available on a run billed to the OpenAI API key')
        try:
            size = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            size = -1
        if self.headers.get('Transfer-Encoding') or not 0 <= size <= MAX_BODY:
            return self._refuse(411, 'the request has no usable length')
        body = self.rfile.read(size) if size else b''
        if len(body) != size:
            self.close_connection = True
            return
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP}
        headers.setdefault('Accept-Encoding', 'identity')
        try:
            answer = lane.send(method, path[len(_PREFIX):] + (f'?{query}' if query else ''),
                               headers, body)
        except (requests.RequestException, OSError) as e:
            _log(f'[codex-key] OpenAI could not be reached: {type(e).__name__}', flush=True)
            return self._refuse(502, 'OpenAI could not be reached')
        self._stream(answer, lane)

    def _stream(self, answer: requests.Response, lane: Lane) -> None:
        self.close_connection = True
        try:
            self.send_response(answer.status_code)
            for k, v in answer.headers.items():
                if k.lower() not in _HOP:
                    self.send_header(k, v)
            self.send_header('Connection', 'close')
            size = answer.headers.get('Content-Length')
            if size is None:
                self.send_header('Transfer-Encoding', 'chunked')
            else:
                self.send_header('Content-Length', size)
            self.end_headers()
            for piece in _pieces(answer.raw):
                if piece:
                    self.wfile.write(piece if size is not None
                                     else b'%x\r\n%s\r\n' % (len(piece), piece))
                    self.wfile.flush()
            if lane.closed:             # a cut connection can look like a finished one
                raise ConnectionError('the run is over')
            if size is None:
                self.wfile.write(b'0\r\n\r\n')
        except Exception as e:
            # Half an answer: the missing end tells Codex it was cut off.
            _log(f'[codex-key] an answer was cut off: {type(e).__name__}', flush=True)
        finally:
            answer.close()


def open_lane(secret: str) -> Lane:
    """A new lane, starting the relay on first use. Raises OSError."""
    global _server
    lane = Lane(secret)
    with _lock:
        if _server is None:
            _server = _Server(('127.0.0.1', 0), _Handler)
            threading.Thread(target=_server.serve_forever, daemon=True,
                             name='codex-key-relay').start()
        _lanes[lane.token] = lane
    return lane


def base_url() -> str:
    assert _server is not None, 'no lane was opened'
    return f'http://127.0.0.1:{_server.server_port}{_PREFIX}'


def without_proxy(env: Mapping[str, str]) -> Dict[str, str]:
    """`env` with the loopback address taken off any proxy, whatever the case
    of the name the user set (Windows treats both as one variable)."""
    set_already = [v for k, v in env.items() if k.lower() == 'no_proxy' and v]
    out = {k: v for k, v in env.items() if k.lower() != 'no_proxy'}
    out['NO_PROXY'] = ','.join(dict.fromkeys([*set_already, '127.0.0.1']))
    return out
