"""P5 transport boundaries without a production service or credentials."""
from __future__ import annotations

import http.server
import importlib
import io
import json
from pathlib import Path
import sys
import threading
import time

from flask import Flask, jsonify, request
import pytest
from werkzeug.serving import make_server, WSGIRequestHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
transport = importlib.import_module('test_run_transport')


def test_loopback_bypasses_proxies_and_never_follows_bearer_redirect(monkeypatch):
    app = Flask(__name__)
    destinations = []

    @app.get('/api/config')
    def config():
        return jsonify(test_run_progress_enabled=True)

    @app.post('/redirect')
    def redirect():
        return '', 307, {'Location': '/destination'}

    @app.post('/destination')
    def destination():
        destinations.append(request.headers.get('Authorization'))
        return jsonify(ok=True)

    class Quiet(WSGIRequestHandler):
        def log_request(self, *args, **kwargs):
            pass

    server = make_server('127.0.0.1', 0, app, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
        monkeypatch.setenv('http_proxy', 'http://127.0.0.1:1')
        monkeypatch.setenv('NO_PROXY', '')
        monkeypatch.setenv('no_proxy', '')
        client = transport.LocalClient(server.server_port, 'project')
        assert client.request('GET', '/api/config')['test_run_progress_enabled'] is True
        with pytest.raises(transport.TransportError, match='http_307'):
            client.request('POST', '/redirect', {}, 'synthetic-test-receipt')
        assert len(destinations) == 0
    finally:
        server.shutdown()
        thread.join(2)
        server.server_close()


@pytest.mark.parametrize('raw,code', [
    (b'[]', 'invalid_response'), (b'null', 'invalid_response'),
    (b'not JSON', 'transport_unavailable'), (b'\xff', 'transport_unavailable'),
    (b'x' * (1024 * 1024 + 1), 'response_too_large'),
], ids=['array', 'null', 'malformed', 'invalid-utf8', 'oversized'])
def test_responses_are_bounded_and_errors_do_not_echo_content(raw, code):
    class Opener:
        def open(self, *args, **kwargs):
            return io.BytesIO(raw)
    client = transport.LocalClient(5199, 'project')
    client.opener = Opener()
    with pytest.raises(transport.TransportError) as caught:
        client.request('GET', '/fixture')
    assert str(caught.value) == code


# -- a late, cut or refused answer ---------------------------------------------

class _Stand:
    """The server's side of one run. `spoil(end, nth)` -> None, 'late', 'cut' or a status."""

    def __init__(self, spoil):
        self.spoil, self.asked, self.arrived, self.warns = spoil, [], {}, []
        self.finalized, self.marked, self.late = set(), False, threading.Event()
        stand = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.answer({'test_run_progress_enabled': True})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                end = self.path.rsplit('/', 1)[1]
                stand.asked.append(end)
                how = stand.spoil(end, stand.asked.count(end))
                if isinstance(how, int):
                    self.send_response(how)
                    self.end_headers()
                    return
                if how == 'cut':
                    self.connection.close()
                    return
                body = json.loads(raw)
                if end == 'submit':
                    for event in body['events']:
                        stand.arrived[event['producer_seq']] = event['payload'].get('n')
                        stand.marked |= event['type'] == 'diagnostic'
                elif end == 'finalize':
                    stand.finalized.add(raw)
                if how == 'late':
                    stand.late.wait(5)
                self.answer({'run': {'run_id': 'a' * 32},
                             'receipt': {'token': 't', 'expires_at': time.time() + 3600},
                             'finalize_capability': {'token': 'c'}})

            def answer(self, body):
                raw = json.dumps(body).encode()
                try:
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass                      # the launcher has hung up

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.handle_error = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def run(self):
        telemetry = transport.Telemetry(
            transport.LocalClient(self.server.server_port, 'p'), self.warns.append)
        try:
            telemetry.send('enroll', 'k', {'runner': 'launcher'})
            for part in range(4):
                telemetry.send('events', 'k', {'events': [
                    {'type': 'x', 'payload': {'n': part * 50 + i}} for i in range(50)]})
            telemetry.send('finalize', 'k', {'exit_code': 0})
            telemetry.close()
        finally:
            self.late.set()
            self.server.shutdown()
            self.server.server_close()
        return self


@pytest.mark.parametrize('how', ['late', 'cut'])
@pytest.mark.parametrize('end', ['submit', 'finalize'])
def test_a_report_whose_answer_is_late_or_cut_is_sent_once_more(monkeypatch, end, how):
    monkeypatch.setattr(transport, 'HTTP_TIMEOUT', 1.0)
    stand = _Stand(lambda e, n: how if (e, n) == (end, 1) else None).run()
    assert sorted(stand.arrived.values()) == list(range(200))
    assert len(stand.finalized) == 1 and stand.asked.count('revoke') == 1
    assert (stand.warns, stand.marked) == ([], False)


def test_an_enrollment_is_never_sent_twice(monkeypatch):
    monkeypatch.setattr(transport, 'HTTP_TIMEOUT', 1.0)
    stand = _Stand(lambda e, n: 'late' if e == 'enroll' else None).run()
    assert stand.asked.count('enroll') == 1
    assert stand.warns == ['transport_unavailable_progress_incomplete']


def test_a_refused_report_is_not_repeated():
    stand = _Stand(lambda e, n: 409 if e == 'finalize' else None).run()
    assert stand.asked.count('finalize') == 1
    assert 'http_409_progress_incomplete' in stand.warns


def test_a_refused_enrollment_is_explained_once():
    stand = _Stand(lambda e, n: 403).run()
    assert stand.asked == ['enroll']
    assert stand.warns == [transport.NOT_STARTED_BY_THE_CHAT]
    assert '`timeout`' in stand.warns[0] and '--timeout-seconds' in stand.warns[0]


def test_only_the_registration_keeps_the_short_limit():
    limits = []

    class Opener:
        def open(self, request, timeout):
            limits.append(timeout)
            return io.BytesIO(b'{}')
    client = transport.LocalClient(5199, 'p')
    client.opener = Opener()
    client.register(1, 'p')
    client.request('GET', '/x')
    assert limits == [2.0, 10.0]
