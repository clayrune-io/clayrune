"""The loopback relay between a key-billed Codex and OpenAI
(docs/CODEX_KEY_BILLING_SPEC.md section 4). The upstream is a local stand-in."""
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from mc import codex_key_relay as relay

KEY = 'sk-' + 'fake-not-a-real-key-0123456789'


class Upstream(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def _answer(self):
        s = self.server
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        s.seen.append((self.command, self.path, dict(self.headers.items()), body))
        if s.mode == 'reply':
            data = b'{"ok": 1}'
            self.send_response(s.status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('x-request-id', 'req_1')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif s.mode == 'redirect':
            self.send_response(307)
            self.send_header('Location', f'http://127.0.0.1:{s.server_port}/elsewhere')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif s.mode == 'drop':
            self.close_connection = True
        else:                           # an answer that comes in pieces
            self.close_connection = True
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            if s.chunked:
                self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            try:
                for i in range(s.pieces):
                    piece = b'data: %d\n\n' % i
                    self.wfile.write(b'%x\r\n%s\r\n' % (len(piece), piece) if s.chunked else piece)
                    self.wfile.flush()
                    s.go.wait(10)
                    s.go.clear()
                if s.chunked and s.mode == 'pieces':
                    self.wfile.write(b'0\r\n\r\n')
            except OSError:
                pass
            if s.mode == 'slow':
                # Sees the end of the connection, as OpenAI would.
                self.connection.settimeout(5)
                try:
                    s.cut.append(self.connection.recv(1) == b'')
                except ConnectionError:
                    s.cut.append(True)
                except OSError:
                    s.cut.append(False)

    do_GET = do_POST = _answer


@pytest.fixture
def lab(monkeypatch):
    up = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
    up.daemon_threads = True
    up.seen, up.mode, up.status, up.pieces, up.cut = [], 'reply', 200, 3, []
    up.go, up.chunked = threading.Event(), True
    threading.Thread(target=up.serve_forever, daemon=True).start()
    logs = []
    monkeypatch.setattr(relay, '_server', None)
    monkeypatch.setattr(relay, '_lanes', {})
    monkeypatch.setattr(relay, '_log', lambda *a, **k: logs.append(' '.join(map(str, a))))
    monkeypatch.setattr(relay, 'UPSTREAM', f'http://127.0.0.1:{up.server_port}/v1')
    for name in ('HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy'):
        monkeypatch.delenv(name, raising=False)
    lane = relay.open_lane(KEY)

    def ask(method='POST', path='/v1/responses', token=lane.token, body=b'{"model": "m"}', **headers):
        c = http.client.HTTPConnection('127.0.0.1', relay._server.server_port, timeout=10)
        auth = {'Authorization': f'Bearer {token}'} if token is not None else {}
        c.request(method, path, body=body, headers={**auth, **headers})
        return c.getresponse()
    yield SimpleNamespace(up=up, lane=lane, ask=ask, logs=logs)
    up.go.set()
    for s in (up, relay._server):
        s.shutdown()
        s.server_close()


def test_the_key_is_put_on_here_and_the_token_goes_no_further(lab):
    r = lab.ask(**{'OpenAI-Beta': 'x', 'Content-Encoding': 'zstd'}, body=b'\x28\xb5raw')
    assert (r.status, r.read(), r.headers['x-request-id']) == (200, b'{"ok": 1}', 'req_1')
    (method, path, headers, body), = lab.up.seen
    assert (method, path, body) == ('POST', '/v1/responses', b'\x28\xb5raw')
    assert headers['Authorization'] == f'Bearer {KEY}'
    assert headers['OpenAI-Beta'] == 'x' and headers['Content-Encoding'] == 'zstd'
    assert lab.lane.token not in json.dumps(headers)


@pytest.mark.parametrize('token', [None, '', 'clayrune-run-guess', KEY])
def test_only_a_runs_own_token_is_let_in(lab, token):
    assert lab.ask(token=token).status == 403
    assert lab.up.seen == []


@pytest.mark.parametrize('method,path', [
    ('POST', '/v1/images/generations'), ('POST', '/v1/files'), ('GET', '/v1/responses/r1'),
    ('GET', '/v1/organization/costs'), ('POST', '/v1/responses/../files'), ('POST', '/responses'),
    ('POST', 'http://example.test/v1/responses')])
def test_only_the_calls_codex_makes_are_passed_on(lab, method, path):
    assert lab.ask(method, path).status == 404
    assert lab.up.seen == []


@pytest.mark.parametrize('method,path', [
    ('POST', '/v1/responses'), ('POST', '/v1/responses/compact'), ('GET', '/v1/models?client=1')])
def test_the_calls_codex_makes(lab, method, path):
    assert lab.ask(method, path).status == 200
    assert lab.up.seen[0][:2] == (method, path)


def test_a_websocket_is_turned_down_so_codex_uses_plain_http(lab):
    assert lab.ask('GET', Upgrade='websocket').status == 426
    assert lab.up.seen == []


def test_a_closed_lane_refuses_and_forgets_the_key(lab):
    other = relay.open_lane(KEY)
    lab.lane.close()
    lab.lane.close()
    assert lab.ask().status == 403 and lab.up.seen == []
    assert KEY not in repr(vars(lab.lane))
    with pytest.raises(ConnectionError):
        lab.lane.send('POST', '/responses', {}, b'')
    assert lab.ask(token=other.token).status == 200


CHUNKED = pytest.mark.parametrize('chunked', [True, False], ids=['chunked', 'ends when it closes'])


@CHUNKED
def test_an_answer_is_passed_on_piece_by_piece(lab, chunked):
    lab.up.mode, lab.up.chunked = 'pieces', chunked
    r = lab.ask()
    for i in range(3):              # each one arrives before the next one is written
        assert r.read(len(b'data: 0\n\n')) == b'data: %d\n\n' % i
        lab.up.go.set()
        time.sleep(0.05)
    assert r.read() == b''


@CHUNKED
def test_closing_the_lane_cuts_the_request_that_is_under_way(lab, chunked):
    lab.up.mode, lab.up.pieces, lab.up.chunked = 'slow', 1, chunked
    r = lab.ask()
    assert r.read(9) == b'data: 0\n\n'
    lab.lane.close()
    lab.up.go.set()
    with pytest.raises((http.client.IncompleteRead, OSError)):
        r.read()                    # not a clean end: Codex must not take it for one
    end = time.time() + 6
    while time.time() < end and not lab.up.cut:
        time.sleep(0.02)
    assert lab.up.cut == [True], 'OpenAI must see the connection end'


def test_nothing_is_sent_twice(lab):
    lab.up.mode = 'drop'
    assert lab.ask().status == 502
    assert len(lab.up.seen) == 1
    lab.up.mode = 'redirect'
    assert lab.ask().status == 307
    assert [s[1] for s in lab.up.seen] == ['/v1/responses'] * 2


def test_an_error_from_openai_reaches_codex_as_it_is(lab):
    lab.up.status = 401
    r = lab.ask()
    assert (r.status, r.read()) == (401, b'{"ok": 1}')


def test_no_log_names_the_key_or_the_token(lab):
    lab.up.mode = 'drop'
    lab.ask()
    lab.up.mode, lab.up.pieces = 'slow', 1
    r = lab.ask()
    r.read(9)
    lab.lane.close()
    lab.up.go.set()
    time.sleep(0.3)
    text = '\n'.join(lab.logs)
    assert text and KEY not in text and lab.lane.token not in text


def test_a_netrc_entry_cannot_replace_the_key(lab, tmp_path, monkeypatch):
    rc = tmp_path / 'netrc'
    rc.write_text('machine 127.0.0.1 login someone password else\n')
    monkeypatch.setenv('NETRC', str(rc))
    assert lab.ask().status == 200
    assert lab.up.seen[0][2]['Authorization'] == f'Bearer {KEY}'


@pytest.mark.parametrize('env,want', [
    ({}, '127.0.0.1'), ({'no_proxy': 'a.test'}, 'a.test,127.0.0.1'),
    ({'NO_PROXY': '127.0.0.1'}, '127.0.0.1')])
def test_a_proxy_is_kept_off_the_loopback_address(env, want):
    out = relay.without_proxy({'HTTPS_PROXY': 'http://p', **env})
    assert out == {'HTTPS_PROXY': 'http://p', 'NO_PROXY': want}
