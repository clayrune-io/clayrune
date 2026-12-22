"""MC-1219: serving the dashboard hides only successful polling access lines."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import logging
import socket
from types import SimpleNamespace

from flask import Flask, request
import pytest
from werkzeug import serving

from mc.listen_socket import Reserved, bind_listener
from mc.polling_access_log import PollingAccessFilter


def test_reserved_listener_keeps_page_errors_and_writes_visible(caplog, monkeypatch):
    app = Flask(__name__)
    poll = '/api/project/sample-project/browser/status'
    requests = [('GET', '/', 200), ('GET', f'{poll}?fresh=1', 200),
                ('GET', f'{poll}?status=500', 500), ('POST', poll, 200)]

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>', methods=['GET', 'POST'])
    def reply(path):
        return 'ok', int(request.args.get('status', '200'))

    make_server = serving.make_server

    def bounded_server(host, port, app, *, threaded, fd):
        def serve_requests():
            with make_server(host, port, app, fd=fd) as server:
                server.timeout = 5
                for _ in requests:
                    server.handle_request()

        return SimpleNamespace(serve_forever=serve_requests)

    monkeypatch.setattr(serving, 'make_server', bounded_server)
    logger = logging.getLogger('werkzeug')
    monkeypatch.setattr(logger, 'filters', list(logger.filters))

    host = '127.0.0.1'
    with bind_listener(socket.AF_INET, host, 0) as listener, ThreadPoolExecutor(1) as executor:
        port = listener.getsockname()[1]
        reserved = Reserved(port, [(host, listener)])
        with caplog.at_level(logging.INFO, logger='werkzeug'):
            server = executor.submit(reserved.serve, app)
            conn = HTTPConnection(host, port, timeout=5)
            try:
                for method, path, status in requests:
                    conn.request(method, path)
                    response = conn.getresponse()
                    assert response.status == status
                    assert response.read() == b'ok'
            finally:
                conn.close()
            server.result(timeout=5)

    access = [record.getMessage() for record in caplog.records if record.name == 'werkzeug']
    assert len(access) == 3
    assert 'GET / HTTP/1.1' in access[0]
    assert f'GET {poll}?status=500 HTTP/1.1' in access[1]
    assert f'POST {poll} HTTP/1.1' in access[2]


@pytest.mark.parametrize(('line', 'status', 'keep'), [
    ('GET /api/project/my_project/agent/status HTTP/1.1', '200', False),
    ('GET /api/project/my_project/browser/status HTTP/1.1', '200', False),
    ('GET /api/project/my_project/test-runs?limit=15&view=poll HTTP/1.1', '200', False),
    ('GET /api/project/my_project/test-runs?limit=15 HTTP/1.1', '200', True),
    ('GET /api/project/my_project/test-runs?view=&view=poll HTTP/1.1', '200', True),
    ('GET /api/background-jobs HTTP/1.1', '200', False),
    ('GET /api/session/trigger-type?session_id=example HTTP/1.0', '200', False),
    ('\x1b[35m\x1b[1mGET /api/system/heartbeat HTTP/1.1\x1b[0m', '204', False),
    ('GET /api/system/heartbeat HTTP/1.1', '299', False),
    ('GET /api/system/heartbeat HTTP/1.1', '101', True),
    ('GET /api/system/heartbeat HTTP/1.1', '304', True),
    ('GET /api/system/heartbeat HTTP/1.1', '401', True),
    ('GET /api/system/heartbeat HTTP/1.1', '500', True),
    ('GET /api/system/heartbeat HTTP/1.1', '20x', True),
    ('GET /api/system/heartbeat EXTRA', '200', True),
    ('GET /api/system/heartbeat?bad#fragment HTTP/1.1', '200', True),
    ('GET /api/system/heartbeat/ HTTP/1.1', '200', True),
    ('GET /api/project//browser/status HTTP/1.1', '200', True),
    ('GET /api/project/one/two/browser/status HTTP/1.1', '200', True),
    ('GET /api/project/my_project/test-runs/enroll HTTP/1.1', '200', True),
    ('GET /api/config?route=/api/system/heartbeat HTTP/1.1', '200', True),
    ('HEAD /api/system/heartbeat HTTP/1.1', '200', True),
    ('POST /api/system/heartbeat HTTP/1.1', '200', True),
    ('PUT /api/system/heartbeat HTTP/1.1', '200', True),
    ('PATCH /api/system/heartbeat HTTP/1.1', '200', True),
    ('DELETE /api/system/heartbeat HTTP/1.1', '200', True),
])
def test_access_record(line, status, keep):
    record = logging.LogRecord('werkzeug', logging.INFO, '', 0,
                               'fe80::1%%4 - - [22/Dec/2026 14:00:00] "%s" %s %s\n',
                               (line, status, '-'), None)
    assert PollingAccessFilter().filter(record) is keep


def test_unexpected_records_pass_without_formatting():
    message = '::1 - - [22/Dec/2026 14:00:00] "%s" %s %s\n'
    args = ('GET /api/system/heartbeat HTTP/1.1', '200', '-')
    record = logging.LogRecord('werkzeug', logging.INFO, '', 0, message, args, None)
    access_filter = PollingAccessFilter()

    for changes in (
        {'name': 'clayrune'}, {'levelno': logging.WARNING}, {'msg': 'Serving requests'},
        {'msg': message.rstrip() + ' %s'}, {'args': {'status': '200'}},
        {'args': ('GET /api/system/heartbeat HTTP/1.1',)},
        {'args': (args[0], '200', object())}, {'args': (args[0], '200', 'n/a')},
    ):
        candidate = logging.makeLogRecord(record.__dict__ | changes)
        assert access_filter.filter(candidate)
