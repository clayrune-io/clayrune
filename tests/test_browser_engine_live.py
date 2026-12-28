"""Both actual engines agree on the desktop UA in five contexts."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mc import browser_engine, state
from mc.blueprints import browser_routes as br

_PAGE = """<!doctype html><body>Browser engine probe<script>
const report = (where, ua) => fetch('/report', {
    method: 'POST', body: JSON.stringify({where, ua})
});
report(location.pathname.slice(1), navigator.userAgent);
if (location.pathname === '/page') {
    const dedicated = new Worker('/dedicated.js');
    dedicated.onmessage = ev => report('dedicated', ev.data);
    const shared = new SharedWorker('/shared.js');
    shared.port.onmessage = ev => report('shared', ev.data);
    navigator.serviceWorker.register('/service.js');
}
</script></body>"""

_SCRIPTS = {
    '/dedicated.js': 'postMessage(navigator.userAgent)',
    '/shared.js': 'onconnect = ev => ev.ports[0].postMessage(navigator.userAgent)',
    '/service.js': """self.oninstall = event => event.waitUntil(fetch('/report', {
        method: 'POST', body: JSON.stringify({where: 'service', ua: navigator.userAgent})
    }));""",
}


def _stop(session):
    br._kill_browser_session(session)
    with br.browser_lock:
        br.browser_sessions.pop(session['session_id'], None)


@pytest.mark.parametrize('installed', [True, False], ids=['installed-chrome', 'playwright'])
def test_desktop_pane_reports_the_actual_major_in_all_contexts(installed, tmp_path, monkeypatch):
    monkeypatch.delenv('MC_BROWSER_CHROMIUM', raising=False)
    monkeypatch.setitem(state.CONFIG, browser_engine.PREFER_CHROME, installed)
    monkeypatch.setitem(state.CONFIG, 'browser_pane_default_ua', True)
    binary = browser_engine.installed_chrome() if installed else browser_engine.bundled_chromium()
    if not binary or br._import_ws() is None:
        pytest.skip('requested browser engine or websocket-client unavailable')
    assert br._find_chromium() == binary
    monkeypatch.setattr(br, '_profiles_root', lambda: str(tmp_path))

    found = {}
    ready = threading.Event()
    contexts = {'page', 'iframe', 'dedicated', 'shared', 'service'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send(self, text, content_type):
            body = text.encode()
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in _SCRIPTS:
                self.send(_SCRIPTS[self.path], 'application/javascript')
            elif self.path == '/page':
                self.send(_PAGE + f'<iframe src="http://localhost:{self.server.server_port}/iframe"></iframe>',
                          'text/html')
            elif self.path == '/iframe':
                self.send(_PAGE, 'text/html')
            else:
                self.send_error(404)

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            found[data['where']] = (data['ua'], self.headers['User-Agent'])
            self.send('{}', 'application/json')
            if contexts <= found.keys():
                ready.set()

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        session = None
        try:
            session, error = br._launch_browser(
                'engine-test', f'http://127.0.0.1:{server.server_port}/page', ephemeral=True)
            assert not error, error
            assert Path(session['chromium']) == Path(binary)
            assert ready.wait(25), found
            version = br._cdp_version(session)['Browser'].split('/')[1]
            ua = found['page'][0]
            assert f' Chrome/{version.split(".")[0]}.0.0.0 ' in ua
            assert {value for pair in found.values() for value in pair} == {ua}, found
        finally:
            if session:
                _stop(session)
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows profiles can switch engines')
def test_switch_keeps_a_windows_pane_profiles_site_state(tmp_path, monkeypatch):
    monkeypatch.delenv('MC_BROWSER_CHROMIUM', raising=False)
    chrome, chromium = browser_engine.installed_chrome(), browser_engine.bundled_chromium()
    if not chrome or not chromium or br._import_ws() is None:
        pytest.skip('both browser engines and websocket-client required')
    monkeypatch.setattr(br, '_named_profiles_root', lambda: str(tmp_path))

    seen = {}
    saved = threading.Event()

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path not in ('/set', '/check'):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            if self.path == '/set':
                self.send_header('Set-Cookie', 'pane_fixture=stored; Path=/; Max-Age=600; HttpOnly')
            self.end_headers()
            body = """<!doctype html><script>
            if (location.pathname === '/set') localStorage.setItem('pane_fixture', 'stored');
            fetch('/state', {method: 'POST', body: localStorage.getItem('pane_fixture') || ''});
            </script>"""
            self.wfile.write(body.encode())

        def do_POST(self):
            seen['storage'] = self.rfile.read(int(self.headers['Content-Length'])).decode()
            seen['cookie'] = self.headers.get('Cookie')
            self.send_response(204)
            self.end_headers()
            saved.set()

    with ThreadingHTTPServer(('127.0.0.1', 0), Site) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for prefer, binary, path in ((False, chromium, 'set'), (True, chrome, 'check'),
                                         (False, chromium, 'check')):
                monkeypatch.setitem(state.CONFIG, browser_engine.PREFER_CHROME, prefer)
                saved.clear()
                seen.clear()
                session, error = br._launch_browser(
                    'engine-test', f'http://127.0.0.1:{server.server_port}/{path}', profile='fixture')
                assert not error, error
                try:
                    assert session['chromium'] == binary
                    assert saved.wait(20), seen
                    assert seen == {'storage': 'stored', 'cookie': 'pane_fixture=stored'}
                finally:
                    _stop(session)
        finally:
            server.shutdown()
            thread.join(timeout=3)
