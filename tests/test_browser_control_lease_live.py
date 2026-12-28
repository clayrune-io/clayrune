"""Exercise the document gate through Flask and Chromium using local HTTPS only."""
import base64
import datetime as dt
import gzip
import hashlib
import http.server
import ssl
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from flask import Flask, request as flask_request

from mc import browser_agent_read as policy
from mc import browser_agent_tabs, browser_operate, browser_page_controls as controls, browser_route_access
from mc import caller_attribution, state
from mc.blueprints import browser_act_routes, browser_elements_routes, browser_screenshot_routes
from mc.blueprints import browser_routes as br
from mc.blueprints import browser_agent_read_routes, local_auth, settings_routes
from mc.browser_hidden_read import _Conn
from mc.browser_control_lease import DocumentGuard
from mc.browser_cdp_requests import ReaderRequests
from mc.secrets_caller_attended import classify_caller


def _wait(predicate, label, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError(label)


def _identity(observation):
    return {key: observation[key] for key in ('target_id', 'document_id')}


@pytest.fixture
def site(tmp_path):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def visit(self):
            host, path = self.headers['Host'], self.path
            seen.append((self.command, host, path))
            port = self.server.server_port
            outside = f'https://outside.test:{port}'
            nested = f'https://nested.test:{port}'
            from browser_action_fixture import serve_action_fixture
            if serve_action_fixture(self, outside, nested):
                return
            if path == '/http-signin-required':
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="local fixture"')
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'<title>Authentication required</title>')
                return
            if path == '/download.bin':
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Disposition', 'attachment; filename="plant-report.bin"')
                self.end_headers()
                self.wfile.write(b'fixture download')
                return
            if path == '/picture.svg':
                color = '#e91a93' if host.startswith('outside.test:') else '#11a144'
                self.send_response(200)
                self.send_header('Content-Type', 'image/svg+xml')
                self.end_headers()
                self.wfile.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80"><rect width="80" height="80" fill="{color}"/></svg>'.encode())
                return
            if path == '/worker.js':
                self.send_response(200)
                self.send_header('Content-Type', 'text/javascript')
                self.end_headers()
                self.wfile.write(b"""
                    self.addEventListener('fetch', event => {
                      if (event.request.mode === 'navigate' && new URL(event.request.url).pathname === '/cached') {
                        event.respondWith(caches.match(event.request));
                      }
                    });
                """)
                return
            if path in ('/redirect', '/worker-redirect'):
                destination = '/cached' if path == '/worker-redirect' else '/redirected'
                self.send_response(302)
                self.send_header('Location', outside + destination)
                self.end_headers()
                return
            pages = {
                '/dashboard': '<!doctype html><title>Dashboard page</title><input value="human state">',
                '/resource-policy': f"""<!doctype html><meta charset="utf-8"><title>Ressourcé policy</title>
                  <img id="outside" src="{outside}/picture.svg" width="80" height="80">
                  <img id="allowed" src="/picture.svg" width="80" height="80">
                  <button onclick="confirm('Background lease dialog')" id="confirm">Confirm</button>
                  <script>
                    const probe = new XMLHttpRequest();
                    probe.open('GET', '{outside}/api');
                    probe.onerror = () => document.body.dataset.xhr = 'blocked';
                    probe.send();
                    fetch('/allowed-api').then(() => document.body.dataset.allowed = 'yes');
                    try {{
                      const socket = new WebSocket('wss://outside.test:{port}/socket');
                      socket.onerror = () => document.body.dataset.socket = 'blocked';
                      socket.onclose = () => document.body.dataset.socket = 'blocked';
                    }} catch {{ document.body.dataset.socket = 'blocked'; }}
                  </script>""",
                '/attended-controls': """<!doctype html><title>Attended controls</title>
                  <input id="first" value="old" onfocus="document.querySelector('#second').focus()">
                  <input id="second" value="untouched">
                  <textarea id="notes">old</textarea>
                  <select id="choice"><option value="a">A</option><option value="b">B</option></select>
                  <div id="editor" contenteditable>old</div><div id="custom" tabindex="0">Custom</div>
                  <script>
                    for (const event of ['input', 'change']) {
                      document.addEventListener(event, ({target}) =>
                        target.dataset.events = (target.dataset.events || '') + event + ' ');
                    }
                  </script>""",
                '/worker-setup': """<!doctype html><script>
                  caches.open('lease-test').then(cache => cache.put('/cached', new Response(
                    '<!doctype html><title>Cached document</title><script>' +
                    'localStorage.cachedVisits = Number(localStorage.cachedVisits || 0) + 1;</' + 'script>',
                    {headers: {'Content-Type': 'text/html'}})))
                    .then(() => navigator.serviceWorker.register('/worker.js'))
                    .then(() => navigator.serviceWorker.ready)
                    .then(() => document.title = 'Worker ready')
                    .catch(error => document.title = 'Worker error: ' + error)
                </script>""",
                '/worker-launch': f"""<!doctype html>
                  <button id="cached" onclick="location.href='{outside}/cached'">Cached page</button>
                  <a id="cached-popup" target="_blank" rel="noopener" href="{outside}/cached">Cached popup</a>""",
                '/agent': f"""<!doctype html><title>Agent page</title>
                  <input id="text"><button id="delay" onclick="setTimeout(() => location.href='{outside}/delay', 1000)">Delay</button>
                  <a id="open" target="_blank" rel="noopener" href="{outside}/popup">Popup</a>
                  <iframe name="child" src="/child"></iframe>
                  <form target="child" method="post" action="{outside}/form"><button id="form">Submit</button></form>
                  <iframe id="remote" src="{nested}/remote"></iframe>
                  <button id="deep" onclick="document.querySelector('#remote').contentWindow.postMessage('submit', '{nested}')">Nested submit</button>""",
                '/remote': f"""<!doctype html><iframe name="deepChild"></iframe>
                  <form target="deepChild" method="post" action="{outside}/deep"></form>
                  <script>onmessage = e => {{if (e.data === 'submit') document.forms[0].submit()}}</script>""",
            }
            payload = pages.get(path, '<!doctype html><p>Child</p>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            if path == '/resource-policy':
                self.send_header('Content-Encoding', 'gzip')
                payload = gzip.compress(payload)
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = visit

        def log_message(self, *args):
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'local test')])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName(host) for host in ('allowed.test', 'outside.test', 'nested.test')
            ]), critical=False)
            .sign(key, hashes.SHA256()))
    spki = key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    cert_pin = base64.b64encode(hashlib.sha256(spki).digest()).decode('ascii')
    cert_path, key_path = tmp_path / 'tls.pem', tmp_path / 'test.key'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert_path, key_path)
    srv.socket = tls.wrap_socket(srv.socket, server_side=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'https://allowed.test:{srv.server_port}', seen, cert_pin
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)


def _raw_targets(pane):
    browser = _Conn(br._cdp_browser_conn(pane, br._cdp_version(pane)))
    try:
        return {t['targetId']: t for t in browser.call('Target.getTargets')['targetInfos']
                if t['type'] == 'page'}
    finally:
        browser.close()


def _native_fixture_click(page, box):
    point = {'x': box['x'] + box['w'] / 2, 'y': box['y'] + box['h'] / 2}
    for event in ('mousePressed', 'mouseReleased'):
        page.call('Input.dispatchMouseEvent', {'type': event, 'button': 'left', 'clickCount': 1, **point})


@pytest.fixture(params=[False, True], ids=['websocket', 'pipe'])
def pane(request, monkeypatch, tmp_path, tmp_path_factory, site):
    if not br._find_chromium() or br._import_ws() is None:
        pytest.skip('Chromium and websocket-client required')
    sessions = {}
    browser_operate.set_enabled(True)
    if not request.param and request.node.originalname not in (
        'test_profile_launch_and_dashboard_boundaries', 'test_passcode_revocation_and_transport_enable',
    ):
        # Exercise the transport-independent lease internals on both real
        # transports. The public-boundary tests below keep the production gate.
        monkeypatch.setattr(browser_route_access, 'pane_uses_pipe', lambda _: True)
    monkeypatch.setattr(state, 'browser_sessions', sessions)
    monkeypatch.setattr(br, 'browser_sessions', sessions)
    # Chromium appends deep Cache Storage paths beneath the named profile.
    profiles = tmp_path_factory.mktemp('bl')
    monkeypatch.setattr(br, '_named_profiles_root', lambda: str(profiles))
    monkeypatch.setattr(br, '_swept_orphans', True)
    monkeypatch.setattr(br, '_SERVER_PORT', 5199)
    monkeypatch.setattr(br, '_UPLOADS_DIR', tmp_path / 'uploads')
    monkeypatch.setattr(br, '_download_dir_for', lambda _: str(tmp_path / 'downloads'))
    monkeypatch.setattr(br, '_cdp_transport_wanted', lambda *_: request.param)
    monkeypatch.setattr(policy, 'policy_path', lambda: tmp_path / 'policy.json')
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (True, 'dispatch', 'lease-probe'))
    base, _, cert_pin = site
    # The three test sites use loopback to stand in for public HTTPS servers.
    # Chromium applies its local-network policy to synthesized document responses.
    fixture_port = base.rsplit(':', 1)[1]
    session, error = br._launch_browser('lease-probe', base + '/dashboard', profile='test-profile',
                                       extra_args=['--no-proxy-server', f'--ignore-certificate-errors-spki-list={cert_pin}',
                                                   '--host-resolver-rules=MAP *.test 127.0.0.1',
                                                   f'--ip-address-space-overrides=127.0.0.1:{fixture_port}=public'])
    assert error is None, error
    try:
        assert (session['port'] is None) == request.param
        _wait(lambda: session.get('live_url') == base + '/dashboard' and session.get('frame'),
              'dashboard page did not paint')
        app = Flask(__name__)
        for bp in (br.bp, browser_act_routes.bp, browser_elements_routes.bp, browser_screenshot_routes.bp,
                   browser_agent_read_routes.bp, settings_routes.bp):
            app.register_blueprint(bp)
        # Flask's test client has no TCP peer port. Give this fixture its own
        # empty set of attribution roots so unrelated agent fixtures cannot
        # turn its dashboard requests into unresolved loopback callers.
        with (patch.dict(state.agent_sessions, clear=True),
              patch.dict(state.tracked_processes, clear=True)):
            yield app.test_client(), session
    finally:
        br._kill_browser_session(session)


def test_http_signin_challenge_in_a_controlled_tab_is_human_only(pane, site, monkeypatch):
    from mc import browser_action_outcome, browser_http_signin

    client, session = pane
    base, seen, _ = site
    policy.set_operate_domains('test-profile', ['allowed.test'])
    start = client.post('/api/browser/act', json={
        'session_id': session['session_id'], 'action': 'navigate', 'url': base + '/attended-controls',
    })
    assert start.status_code == 200, start.json
    sid = start.json['session_id']
    tab = browser_agent_tabs.get_tab(sid)
    assert tab and tab.control
    seq = browser_action_outcome.checkpoint(session)
    result = client.post('/api/browser/act', json={
        'session_id': sid, 'action': 'navigate', 'url': base + '/http-signin-required',
    })
    assert result.status_code == 409 and result.json['error'] == 'http_signin_human_only', result.json
    expected = {'kind': 'http_signin_human_only', 'host': 'allowed.test',
                'message': 'Only a person can answer a site sign-in in a dashboard browser tab.'}
    assert expected in result.json.get('notices', []), result.json
    assert browser_action_outcome.notices_after(session, seq, target=tab.target_id)[1] == [expected]
    assert browser_http_signin.visible(session, tab.target_id) is None
    assert len([path for _, _, path in seen if path == '/http-signin-required']) == 1
    assert session['live_url'] == base + '/dashboard'
    monkeypatch.setattr(browser_route_access, 'classify_caller',
                        lambda *_, **__: (True, 'dispatch', 'signin-launch-probe'))
    launch = client.post('/api/browser/launch', json={
        'profile': 'test-profile', 'url': base + '/http-signin-required',
    })
    assert launch.status_code == 409 and launch.json['error'] == 'http_signin_human_only', launch.json
    assert launch.json['detail'] == expected['message']


def test_controls_are_fenced_before_local_documents_reach_the_server(pane, site, monkeypatch):
    client, session = pane
    base, seen, _ = site
    human_target = session['active_target_id']

    def post(route, sid, **data):
        return client.post('/api/browser/' + route, json={'session_id': sid, **data})

    denied = post('act', session['session_id'], action='navigate', url=base + '/agent')
    assert denied.status_code == 403 and denied.json['error'] == 'agent_operate_off'
    assert not session.get('control_tabs')
    policy.set_operate_domains('test-profile', ['allowed.test', 'nested.test'])
    start = post('act', session['session_id'], action='navigate', url=base + '/agent')
    assert start.status_code == 200, start.json
    sid = start.json['session_id']
    tab = browser_agent_tabs.get_tab(sid)
    assert tab and tab.control
    assert session['active_target_id'] == human_target and session['live_url'] == base + '/dashboard'
    assert session['tabs'][tab.target_id]['agent_control']
    _wait(lambda: any(url.endswith('/remote') for url in tab.control.remote_frames.copy().values()),
          'allowed cross-site child never committed')

    observation = _identity(post('elements', sid).json)
    typed = post('act', sid, action='type', selector='#text', value='example', **observation)
    assert typed.status_code == 200, (typed.json, tab.control.remote_frames,
        controls.PanePage(session, tab.target_id, require_active=False).call('Page.getFrameTree'))
    key = post('act', sid, action='key', selector='#text', key='Backspace', **observation)
    assert key.status_code == 422 and key.json['error'] == 'unsupported'
    elements = post('elements', sid).json['elements']
    assert next(el for el in elements if el['tag'] == 'input')['value'] == 'example'
    screenshot = post('screenshot', sid)
    assert screenshot.status_code == 200, screenshot.json
    assert Path(screenshot.json['path']).is_file()

    count = tab.control.refused[0]
    delayed = post('act', sid, action='click', selector='#delay', **observation)
    assert delayed.status_code == 200, delayed.json
    assert tab.control.refused[0] == count
    _wait(lambda: tab.control.refused[0] > count, 'delayed navigation was not intercepted')

    before = _raw_targets(session)
    popup = next(el for el in elements if el['label'] == 'Popup')
    box = popup['box']
    unbound = post('act', sid, action='click', x=box['x'] + box['w'] / 2, y=box['y'] + box['h'] / 2,
                   **observation)
    assert unbound.status_code == 422 and unbound.json['error'] == 'unsupported'
    closed_before = set(session.get('closed_control_targets', ()))
    _native_fixture_click(controls.PanePage(session, tab.target_id, require_active=False), box)
    _wait(lambda: set(session.get('closed_control_targets', ())) - closed_before,
          'the blocked popup was not destroyed')
    _wait(lambda: _raw_targets(session).keys() == before.keys(), 'blocked popup stayed open')

    for selector in ('#form', '#deep'):
        count = tab.control.refused[0]
        submission = post('act', sid, action='click', selector=selector, **observation)
        assert submission.status_code in (200, 403), submission.json
        _wait(lambda: tab.control.refused[0] > count, f'{selector} form was not intercepted')

    redirect = post('act', sid, action='navigate', url=base + '/redirect')
    assert redirect.status_code == 403 and redirect.json['error'] == 'redirect_off_list'
    assert not any(host.startswith('outside.test:') for _, host, _ in seen), seen
    assert session['active_target_id'] == human_target and session['live_url'] == base + '/dashboard'
    frame_seq = session['frame_seq']
    human_page = controls.PanePage(session, human_target)
    human_page.call('Runtime.evaluate', {'expression': "document.body.style.background = '#8c1'"})
    _wait(lambda: session['frame_seq'] > frame_seq, 'dashboard stopped painting during control')

    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (True, 'dispatch', 'other-caller'))
    someone_else = post('elements', sid)
    assert someone_else.status_code == 404 and someone_else.json['error'] == 'unknown_session'
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (True, 'dispatch', 'lease-probe'))

    def tab_action(action):
        return post('tab', session['session_id'], action=action, target_id=tab.target_id)

    assert tab_action('activate').status_code == 200
    _wait(lambda: session['active_target_id'] == tab.target_id and session.get('frame'),
          'agent tab did not paint when selected')
    frame_seq = session['frame_seq']
    assert post('screenshot', sid, full_page=True).status_code == 200
    _wait(lambda: session['frame_seq'] > frame_seq, 'capture did not request a replacement frame')
    assert tab_action('close').status_code == 200
    _wait(lambda: browser_agent_tabs.get_tab(sid) is None, 'closed tab remains registered')
    _wait(lambda: session['active_target_id'] == human_target, 'dashboard tab did not return')

    restarted = post('act', session['session_id'], action='navigate', url=base + '/agent')
    assert restarted.status_code == 200, restarted.json
    next_sid = restarted.json['session_id']
    assert next_sid != sid
    next_tab = browser_agent_tabs.get_tab(next_sid)
    assert next_tab and next_tab.control
    next_target = next_tab.target_id
    next_tab.control.deadline = time.monotonic() - 1
    _wait(lambda: browser_agent_tabs.get_tab(next_sid) is None, 'idle lease stayed open')
    assert next_target not in _raw_targets(session)

    started_again = post('act', session['session_id'], action='navigate', url=base + '/agent')
    assert started_again.status_code == 200, started_again.json
    next_sid = started_again.json['session_id']
    next_target = session['control_tabs']['lease-probe'].target_id
    policy.set_operate_domains('test-profile', [])
    _wait(lambda: browser_agent_tabs.get_tab(next_sid) is None, 'policy revocation left a lease open')
    assert next_target not in _raw_targets(session)


def test_navigation_to_a_document_served_by_an_off_list_worker(pane, site):
    client, session = pane
    base, seen, _ = site
    outside = base.replace('allowed.test', 'outside.test')
    root = controls.PanePage(session, session['root_target_id'])
    root.call('Page.navigate', {'url': outside + '/worker-setup'})

    def evaluate(page, expression):
        value = page.call('Runtime.evaluate', {'expression': expression})
        return value.get('result', {}).get('value')

    def worker_setup():
        title = evaluate(root, 'document.title') or ''
        return title if title.startswith('Worker ') else None

    assert _wait(worker_setup, 'fixture worker did not install') == 'Worker ready'
    root.call('Page.navigate', {'url': outside + '/cached'})
    _wait(lambda: evaluate(root, 'localStorage.cachedVisits') == '1', 'worker did not serve the cached document')
    root.call('Page.navigate', {'url': base + '/dashboard'})
    _wait(lambda: evaluate(root, 'document.title') == 'Dashboard page', 'dashboard navigation did not finish')
    policy.set_operate_domains('test-profile', ['allowed.test'])

    def act(sid, **data):
        return client.post('/api/browser/act', json={'session_id': sid, **data})

    first = act(session['session_id'], action='navigate', url=base + '/worker-redirect')
    assert first.status_code == 403 and first.json['error'] == 'redirect_off_list', first.json
    tab = session['control_tabs']['lease-probe']
    assert tab.control and tab.target_id
    assert tab.control.refused[1] == outside + '/cached'
    sid = tab.handle
    start = act(sid, action='navigate', url=base + '/worker-launch')
    assert start.status_code == 200, start.json
    page = controls.PanePage(session, tab.target_id, require_active=False)
    _wait(lambda: evaluate(page, "Boolean(document.querySelector('#cached'))"), 'fixture controls did not render')
    before = _raw_targets(session).keys()
    observation = client.post('/api/browser/elements', json={'session_id': sid}).json
    count = tab.control.refused[0]
    click = act(sid, action='click', selector='#cached', **_identity(observation))
    assert click.status_code in (200, 403), click.json
    _wait(lambda: tab.control.refused[0] > count, 'no request-stage refusal for navigation')
    assert tab.control.refused[1] == outside + '/cached'
    closed_before = set(session.get('closed_control_targets', ()))
    box = next(element['box'] for element in observation['elements'] if element['label'] == 'Cached popup')
    _native_fixture_click(page, box)
    _wait(lambda: set(session.get('closed_control_targets', ())) - closed_before,
          'the popup serving a cached page was not destroyed')
    _wait(lambda: _raw_targets(session).keys() == before, 'blocked popup stayed open')
    assert page.call('Page.getFrameTree')['frameTree']['frame']['url'] == base + '/worker-launch'

    # The cached script increments a shared counter if it reaches a renderer,
    # even if a later navigation or tab close would hide it from the frame tree.
    root.call('Page.navigate', {'url': outside + '/cached'})
    _wait(lambda: evaluate(root, 'document.title') == 'Cached document', 'dashboard lost worker access')
    assert evaluate(root, 'localStorage.cachedVisits') == '2'
    assert not any(path == '/cached' for _, _, path in seen)


def test_lease_blocks_off_list_resources_and_keeps_dialogs_and_downloads_separate(pane, site):
    client, session = pane
    base, seen, _ = site
    policy.set_operate_domains('test-profile', ['allowed.test'])
    response = client.post('/api/browser/act', json={
        'session_id': session['session_id'], 'action': 'navigate', 'url': base + '/resource-policy'})
    assert response.status_code == 200, response.json
    tab = session['control_tabs']['lease-probe']
    agent = controls.PanePage(session, tab.target_id, require_active=False)
    human = controls.PanePage(session, session['root_target_id'])

    def js(page, expression):
        return page.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True})['result'].get('value')

    _wait(lambda: js(agent, 'document.body.dataset.allowed') == 'yes', 'the allowlisted API failed')
    assert js(agent, 'document.title') == 'Ressourcé policy'
    _wait(lambda: js(agent, "document.body.dataset.socket === 'blocked'"), 'the socket did not settle')
    _wait(lambda: js(agent, 'document.querySelector("#allowed").naturalWidth') == 80, 'the allowlisted image failed')
    assert js(agent, 'document.querySelector("#outside").naturalWidth') == 0
    shot = client.post('/api/browser/screenshot', json={'session_id': tab.handle})
    assert shot.status_code == 200, shot.json
    with Image.open(shot.json['path']) as image:
        colors = dict((color, count) for count, color in image.convert('RGB').getcolors(image.width * image.height))
    assert colors.get((17, 161, 68), 0) >= 100
    assert (233, 26, 147) not in colors
    assert not any(host.startswith('outside.test:') for _, host, _ in seen)

    js(agent, "setTimeout(() => confirm('Background lease dialog'), 10) && true")
    _wait(lambda: tab.target_id in session.get('dialogs_by_target', {}), 'background dialog was not tracked')
    assert session.get('dialog') is None
    assert js(human, 'document.title') == 'Dashboard page'
    client.post('/api/browser/tab', json={'session_id': session['session_id'],
                'target_id': tab.target_id, 'action': 'activate'})
    _wait(lambda: (session.get('dialog') or {}).get('target_id') == tab.target_id, 'visible dialog did not follow its tab')
    first_generation = session['dialog']['dialog_generation']
    response = client.post('/api/browser/dialog', headers={'Origin': 'http://localhost:5199'}, json={
        'session_id': session['session_id'], 'target_id': tab.target_id,
        'dialog_generation': first_generation, 'accept': False})
    assert response.status_code == 200, response.json
    _wait(lambda: tab.target_id not in session.get('dialogs_by_target', {}), 'dialog answer did not reach its tab')
    js(agent, "setTimeout(() => confirm('Background lease dialog'), 10) && true")
    second = _wait(lambda: session.get('dialog'), 'second dialog did not open')
    assert second['dialog_generation'] != first_generation
    answer = {'session_id': session['session_id'], 'target_id': tab.target_id, 'accept': False}
    assert client.post('/api/browser/dialog', json={**answer, 'dialog_generation': first_generation}).status_code == 409
    assert session['dialog'] is second
    assert client.post('/api/browser/dialog', json={**answer, 'dialog_generation': second['dialog_generation']}).status_code == 200
    _wait(lambda: session.get('dialog') is None, 'second dialog answer did not reach its tab')

    response = client.post('/api/browser/act', json={
        'session_id': tab.handle, 'action': 'navigate', 'url': base + '/download.bin'})
    assert response.status_code == 502 and response.json['error'] == 'navigation_failed', response.json
    assert not tuple(Path(session['download_dir']).iterdir())
    assert list(Path(shot.json['path']).parent.parent.glob('bpdl_*')) == []
    client.post('/api/browser/tab', json={'session_id': session['session_id'],
                'target_id': session['root_target_id'], 'action': 'activate'})
    _wait(lambda: session['active_target_id'] == session['root_target_id'], 'the human tab did not return')
    assert human.call('Page.navigate', {'url': base + '/download.bin'}).get('isDownload')
    saved = _wait(lambda: next((item for item in (session.get('downloads') or {}).copy().values()
                              if item.get('uploads_path')), None), 'human download did not reach uploads')
    assert Path(saved['uploads_path']).read_bytes() == b'fixture download'


def test_profile_launch_and_dashboard_boundaries(pane, site, monkeypatch):
    client, session = pane
    base, seen, _ = site
    origin = {'Origin': 'http://localhost:5199'}
    human_target = session['active_target_id']
    owner = 'launch-probe'
    monkeypatch.setitem(state.agent_sessions, owner, {'trigger_type': 'manual'})

    def caller(*_):
        status = flask_request.headers.get('X-Test-Attribution', caller_attribution.UNATTRIBUTED)
        return caller_attribution.Attribution(status, owner if status == caller_attribution.ATTRIBUTED else '')

    monkeypatch.setattr(caller_attribution, 'attribute_caller', caller)
    monkeypatch.setattr(controls, 'classify_caller', classify_caller)
    managed = {**origin, 'X-Test-Attribution': caller_attribution.ATTRIBUTED}
    unknown = {**origin, 'X-Test-Attribution': caller_attribution.UNAVAILABLE}
    launch = {'profile': 'test-profile', 'url': base + '/resource-policy'}
    sid = session['session_id']
    dashboard_calls = [
        ('GET', f'/api/browser/frames?session_id={sid}', {}),
        ('GET', f'/api/browser/stream?session_id={sid}', {}),
        ('POST', '/api/browser/tab', {'session_id': sid, 'target_id': human_target, 'action': 'close'}),
        ('POST', '/api/browser/tab', {'session_id': sid, 'target_id': human_target, 'action': 'activate'}),
        ('POST', '/api/browser/file-chooser', {'session_id': sid}),
        ('POST', '/api/browser/stop', {'session_id': sid}),
        ('POST', '/api/browser/input', {'session_id': sid, 'type': 'navigate', 'url': base + '/resource-policy'}),
        ('POST', '/api/browser/selection', {'session_id': sid}),
    ]
    unresolved_streams = []
    for enabled in (False, True):
        browser_operate.set_enabled(enabled)
        if enabled:
            for reply in unresolved_streams:
                assert next(iter(reply.response), None) is None
                reply.close()
        for method, path, data in dashboard_calls:
            denied = client.open(path, method=method, headers=managed, json=data)
            assert denied.status_code == 403 and denied.json['error'] == 'human_only', (path, denied.json)
            if enabled:
                refused = client.open(path, method=method, headers=unknown, json=data)
                assert refused.status_code == 403 and refused.json['error'] == 'caller_unknown', (path, refused.json)
        if not enabled:
            refused = client.post('/api/browser/launch', headers=managed, json=launch)
            assert refused.status_code == 403 and refused.json['error'] == 'unattended_operate_disabled'
            refused_navigation = client.post('/api/browser/act', headers=managed, json={
                'session_id': sid, 'action': 'navigate', 'url': launch['url']})
            assert refused_navigation.status_code == 403
            # Attribution may be unavailable for a desktop or tunnel client.
            assert client.post('/api/browser/tab', headers=unknown, json=dashboard_calls[3][2]).status_code == 200
            for _, path, _ in dashboard_calls[:2]:
                reply = client.get(path, headers=unknown, buffered=False)
                assert reply.status_code == 200 and next(iter(reply.response))
                unresolved_streams.append(reply)

    for path in ('frames', 'stream'):
        reply = client.get(f'/api/browser/{path}?session_id={sid}', buffered=False)
        assert reply.status_code == 200 and next(iter(reply.response))
        reply.close()
    assert client.post('/api/browser/selection', json={'session_id': sid}).status_code == 200
    assert client.post('/api/browser/launch', headers=unknown, json=launch).status_code == 403
    policy.set_operate_domains('test-profile', ['allowed.test'])
    if session['cdp'] is None:
        refused = client.post('/api/browser/launch', headers=managed, json=launch)
        assert refused.status_code == 409 and refused.json['error'] == 'pipe_required'
        assert not session.get('control_tabs')
    else:
        refused = client.post('/api/browser/launch', headers=managed, json={
            **launch, 'url': base.replace('allowed.test', 'outside.test') + '/resource-policy'})
        assert refused.status_code == 403 and refused.json['error'] == 'domain_not_allowed'
        blank = client.post('/api/browser/launch', headers=managed, json={'profile': launch['profile']})
        assert blank.status_code == 200 and blank.json['url'] == 'about:blank', blank.json
        navigated = client.post('/api/browser/act', headers=managed, json={
            'session_id': blank.json['session_id'], 'action': 'navigate', 'url': launch['url']})
        assert navigated.status_code == 200 and navigated.json['session_id'] == blank.json['session_id'], navigated.json
        opened = client.post('/api/browser/launch', headers=managed, json=launch)
        assert opened.status_code == 200, opened.json
        assert opened.json['session_id'] == blank.json['session_id']
        tab = browser_agent_tabs.get_tab(opened.json['session_id'])
        assert tab is not None and tab.owner == owner and tab.target_id != human_target
        assert opened.json['url'] == launch['url']
        assert client.post('/api/browser/stop', headers=managed, json={
            'session_id': opened.json['session_id']}).status_code == 200
        _wait(lambda: browser_agent_tabs.get_tab(tab.handle) is None, 'the managed target did not close')
    assert session['active_target_id'] == human_target
    assert session['live_url'] == base + '/dashboard'
    assert not any(host.startswith('outside.test:') for _, host, _ in seen)


def test_passcode_revocation_and_transport_enable(pane, site, monkeypatch, tmp_path):
    client, session = pane
    base, _, _ = site
    headers = {'Origin': 'http://localhost:5199'}
    passcode = 'local-fixture-passcode'
    key = browser_operate.CONFIG_KEY
    grant_path = '/api/browser/profiles/test-profile/agent-operate'
    auth_path = tmp_path / 'dashboard-auth.json'
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', auth_path)
    monkeypatch.setattr(br, '_cdp_transport_wanted', lambda *_: True)
    local_auth._local_auth_set_passcode(passcode)
    original = auth_path.read_bytes()
    response = client.put('/api/config', headers=headers, json={key: True, 'passcode': passcode})
    if session['cdp'] is None:
        assert response.status_code == 409 and 'pipe' in response.json['error']
        # Exercise a pre-existing lease's revocation on WebSocket too.
        monkeypatch.setattr(browser_route_access, 'pane_uses_pipe', lambda _: True)
        browser_operate.set_enabled(True)
    else:
        assert response.status_code == 200, response.json
    assert client.put(grant_path, headers=headers, json={'domains': ['allowed.test'], 'passcode': passcode}).status_code == 200
    opened = client.post('/api/browser/act', json={
        'session_id': session['session_id'], 'action': 'navigate', 'url': base + '/resource-policy'})
    assert opened.status_code == 200, opened.json
    handle = opened.json['session_id']
    saved = browser_operate.grant('test-profile')
    assert saved is not None and saved.current()
    auth_path.write_bytes(b'{')
    disabled = client.put('/api/config', headers=headers, json={key: False})
    assert disabled.status_code == 200, disabled.json
    assert not saved.current() and not browser_operate.enabled() and not browser_operate.profiles()
    assert client.put(grant_path, headers=headers, json={'domains': []}).status_code == 200
    _wait(lambda: browser_agent_tabs.get_tab(handle) is None, 'revoked target did not close')

    auth_path.write_bytes(original)
    browser_operate.set_enabled(True)
    policy.set_operate_domains('test-profile', ['allowed.test'])
    saved = browser_operate.grant('test-profile')
    auth_path.write_bytes(b'[]')
    assert saved is not None and not saved.current()
    assert not browser_operate.enabled() and not browser_operate.profiles()
    assert client.put(grant_path, headers=headers, json={'domains': []}).status_code == 200
    assert session['status'] == 'running'


@pytest.mark.parametrize('kind', ['page', 'iframe'])
def test_recursive_attach_error_ends_live_lease(pane, site, monkeypatch, kind):
    client, session = pane
    base, seen, _ = site
    policy.set_operate_domains('test-profile', ['allowed.test', 'nested.test'])
    event = DocumentGuard.event
    rejected = []

    def event_with_attach_error(self, msg):
        pending = self.pending.get(msg.get('id'))
        if pending and pending[0] == 'children' and pending[1].kind == kind:
            rejected.append(pending[1].lease.root)
            msg = {'id': msg['id'], 'error': {'message': 'fixture attach acknowledgement error'}}
        return event(self, msg)

    monkeypatch.setattr(DocumentGuard, 'event', event_with_attach_error)
    opened = client.post('/api/browser/act', json={
        'session_id': session['session_id'], 'action': 'navigate', 'url': base + '/agent'})
    if kind == 'page':
        assert opened.status_code in (409, 502) and opened.json['error'] in ('lease_ended', 'lease_unavailable')
        assert not any(path == '/agent' for _, _, path in seen)
    root = _wait(lambda: rejected and rejected[0], 'the requested target did not reach recursive attach')
    _wait(lambda: root not in {item['id'] for item in br._cdp_targets(session)}, 'failed lease survived')
    assert session['active_target_id'] == session['root_target_id'] and session['status'] == 'running'


def test_detached_lease_is_closed_after_a_close_failure(pane, site, monkeypatch):
    client, session = pane
    policy.set_operate_domains('test-profile', ['allowed.test'])
    original_tick, original_send = DocumentGuard.tick, DocumentGuard._send
    inject = threading.Event()
    detach = threading.Event()
    attempted = []

    def send(guard, method, params, sid=None, pending=None):
        if method == 'Target.closeTarget' and detach.is_set():
            attempted.append(params['targetId'])
            if len(attempted) == 1:
                msg_id = next(guard.ids)
                if pending:
                    guard.pending[msg_id] = pending
                guard.event({'id': msg_id, 'result': {'success': False}})
                return
        return original_send(guard, method, params, sid, pending)

    def tick(guard):
        if inject.is_set() and not detach.is_set() and guard.by_id:
            target = next(iter(guard.by_id.values()))
            detach.set()
            guard._send('Target.detachFromTarget', {'sessionId': target.sid})
        original_tick(guard)

    monkeypatch.setattr(DocumentGuard, '_send', send)
    monkeypatch.setattr(DocumentGuard, 'tick', tick)
    response = client.post('/api/browser/act', json={'session_id': session['session_id'],
                           'action': 'navigate', 'url': site[0] + '/resource-policy'})
    assert response.status_code == 200, response.json
    tab = session['control_tabs']['lease-probe']
    target = tab.target_id
    inject.set()
    _wait(lambda: target not in _raw_targets(session), 'the detached tab was not destroyed')
    assert attempted.count(target) >= 2
    _wait(lambda: browser_agent_tabs.get_tab(tab.handle) is None, 'the destroyed tab stayed registered')


def test_disabling_operate_revokes_queued_work_and_screenshot_publication(pane, site, monkeypatch):
    client, session = pane
    policy.set_operate_domains('test-profile', ['allowed.test'])

    def start():
        response = client.post('/api/browser/act', json={'session_id': session['session_id'],
                               'action': 'navigate', 'url': site[0] + '/attended-controls'})
        assert response.status_code == 200, response.json
        return session['control_tabs']['lease-probe']

    first = start()
    observation = client.post('/api/browser/elements', json={'session_id': first.handle})
    assert observation.status_code == 200, observation.json
    identity = _identity(observation.json)
    page = controls.PanePage(session, first.target_id, require_active=False)
    page.call('Runtime.evaluate', {'expression': 'first.setSelectionRange(3, 3)'})
    typed = client.post('/api/browser/act', json={'session_id': first.handle, 'action': 'type',
                        'selector': '#first', 'value': '!', **identity})
    assert typed.status_code == 200 and typed.json['input_method'] == 'element'
    fields = page.call('Runtime.evaluate', {
        'expression': '[first.value, second.value, document.activeElement.id]', 'returnByValue': True,
    })['result']['value']
    assert fields == ['old!', 'untouched', 'second']
    custom = client.post('/api/browser/act', json={'session_id': first.handle, 'action': 'type',
                         'selector': '#custom', 'value': 'fixture', **identity})
    assert custom.status_code == 422 and custom.json['error'] == 'unsupported'
    dispatch = ReaderRequests.dispatch
    sent = []

    def disable_before_dispatch(reader, pending, send):
        if pending.lease and pending.method == 'Runtime.evaluate':
            browser_operate.set_enabled(False)

            def record(*args, **kwargs):
                sent.append(pending.method)
                return send(*args, **kwargs)

            return dispatch(reader, pending, record)
        return dispatch(reader, pending, send)

    with monkeypatch.context() as patch:
        patch.setattr(ReaderRequests, 'dispatch', disable_before_dispatch)
        action = client.post('/api/browser/act', json={'session_id': first.handle, 'action': 'fill',
                             'selector': '#first', 'value': 'fixture', **identity})
    assert action.status_code == 409 and action.json['error'] == 'lease_ended'
    assert not sent
    _wait(lambda: first.target_id not in _raw_targets(session), 'the disabled lease stayed open')

    browser_operate.set_enabled(True)
    second = start()
    frame_before = session['frame_seq']
    client.post('/api/browser/tab', json={'session_id': session['session_id'],
                'target_id': second.target_id, 'action': 'activate'})
    _wait(lambda: session['active_target_id'] == second.target_id and session['frame_seq'] > frame_before,
          'the reapproved tab did not paint before capture')
    capture = browser_screenshot_routes._capture

    def disable_after_capture(*args):
        result = capture(*args)
        browser_operate.set_enabled(False)
        return result

    monkeypatch.setattr(browser_screenshot_routes, '_capture', disable_after_capture)
    shot = client.post('/api/browser/screenshot', json={'session_id': second.handle})
    assert shot.status_code == 409 and shot.json['error'] == 'lease_ended'
    assert br._UPLOADS_DIR is not None
    assert not list(Path(br._UPLOADS_DIR).glob('browser_shots/*.png'))


def test_attended_edit_stays_bound_when_focus_moves(pane, site, monkeypatch):
    client, session = pane
    base, _, _ = site
    browser_operate.set_enabled(False)
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (False, 'manual', 'lease-probe'))
    page = controls.PanePage(session, session['root_target_id'])
    url = base + '/attended-controls'
    page.call('Page.navigate', {'url': url})
    _wait(lambda: page.call('Runtime.evaluate', {'expression': 'Boolean(document.querySelector("#first"))'})
          .get('result', {}).get('value'), 'attended controls did not load')
    page.call('Runtime.evaluate', {'expression': 'document.querySelector("#first").setSelectionRange(1, 2)'})
    observation = client.post('/api/browser/elements', json={'session_id': session['session_id']})
    assert observation.status_code == 200, observation.json

    def edit(action, selector, value):
        return client.post('/api/browser/act', json={'session_id': session['session_id'],
                           'action': action, 'selector': selector, 'value': value, **_identity(observation.json)})

    for selector, action, text in (('#first', 'type', '!'), ('#notes', 'fill', 'notes'),
                                   ('#choice', 'type', 'B'), ('#editor', 'fill', 'editor')):
        result = edit(action, selector, text)
        assert result.status_code == 200 and result.json['input_method'] == 'element', result.json
    observed = page.call('Runtime.evaluate', {'expression': """['first', 'second', 'notes', 'choice', 'editor']
      .map(id => { const el = document.getElementById(id); return [el.value ?? el.textContent, el.dataset.events || '']; })""",
      'returnByValue': True})['result']['value']
    assert observed == [['ol!d', 'input change '], ['untouched', ''], ['notes', 'input change '],
                        ['b', 'input change '], ['editor', 'input change ']]
    fallback = edit('type', '#custom', 'value')
    assert fallback.status_code == 200 and fallback.json['input_method'] == 'native_fallback'
