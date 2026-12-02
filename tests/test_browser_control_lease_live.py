"""Exercise the document gate through Flask and Chromium using local HTTPS only."""
import base64
import datetime as dt
import hashlib
import http.server
import ssl
import threading
import time
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from flask import Flask

from mc import browser_agent_read as policy, browser_agent_tabs, browser_page_controls as controls, state
from mc.blueprints import browser_act_routes, browser_elements_routes, browser_screenshot_routes
from mc.blueprints import browser_routes as br
from mc.browser_hidden_read import _Conn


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
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(pages.get(path, '<!doctype html><p>Child</p>').encode())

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


@pytest.fixture(params=[False, True], ids=['websocket', 'pipe'])
def pane(request, monkeypatch, tmp_path, tmp_path_factory, site):
    if not br._find_chromium() or br._import_ws() is None:
        pytest.skip('Chromium and websocket-client required')
    sessions = {}
    monkeypatch.setitem(state.CONFIG, 'browser_unattended_operate_enabled', True)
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
    monkeypatch.setattr(controls, 'classify_caller', lambda *_: (True, 'dispatch', 'lease-probe'))
    policy.set_policy('test-profile', True, ['allowed.test'])
    base, _, cert_pin = site
    session, error = br._launch_browser('lease-probe', base + '/dashboard', profile='test-profile',
                                       extra_args=['--no-proxy-server', f'--ignore-certificate-errors-spki-list={cert_pin}',
                                                   '--host-resolver-rules=MAP *.test 127.0.0.1'])
    assert error is None, error
    try:
        assert (session['port'] is None) == request.param
        _wait(lambda: session.get('live_url') == base + '/dashboard' and session.get('frame'),
              'dashboard page did not paint')
        app = Flask(__name__)
        for bp in (br.bp, browser_act_routes.bp, browser_elements_routes.bp, browser_screenshot_routes.bp):
            app.register_blueprint(bp)
        yield app.test_client(), session
    finally:
        br._kill_browser_session(session)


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
    assert key.status_code == 200, key.json
    elements = post('elements', sid).json['elements']
    assert next(el for el in elements if el['tag'] == 'input')['value'] == 'exampl'
    screenshot = post('screenshot', sid)
    assert screenshot.status_code == 200, screenshot.json
    assert Path(screenshot.json['path']).is_file()

    count = tab.control.refused[0]
    delayed = post('act', sid, action='click', selector='#delay', **observation)
    assert delayed.status_code == 200, delayed.json
    assert tab.control.refused[0] == count
    _wait(lambda: tab.control.refused[0] > count, 'delayed navigation was not intercepted')

    count = tab.control.refused[0]
    before = _raw_targets(session)
    popup = next(el for el in elements if el['label'] == 'Popup')
    box = popup['box']
    pressed = post('act', sid, action='click', x=box['x'] + box['w'] / 2, y=box['y'] + box['h'] / 2,
                   **observation)
    assert pressed.status_code in (200, 403), pressed.json
    _wait(lambda: tab.control.refused[0] > count, 'popup navigation was not intercepted')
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

    monkeypatch.setattr(controls, 'classify_caller', lambda *_: (True, 'dispatch', 'other-caller'))
    someone_else = post('elements', sid)
    assert someone_else.status_code == 404 and someone_else.json['error'] == 'unknown_session'
    monkeypatch.setattr(controls, 'classify_caller', lambda *_: (True, 'dispatch', 'lease-probe'))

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
    next_tab.control.deadline = time.monotonic() - 1
    _wait(lambda: browser_agent_tabs.get_tab(next_sid) is None, 'idle lease stayed open')

    started_again = post('act', session['session_id'], action='navigate', url=base + '/agent')
    assert started_again.status_code == 200, started_again.json
    next_sid = started_again.json['session_id']
    policy.set_operate_domains('test-profile', [])
    _wait(lambda: browser_agent_tabs.get_tab(next_sid) is None, 'policy revocation left a lease open')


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
    elements = observation['elements']
    box = next(element['box'] for element in elements if element['label'] == 'Cached popup')
    popup_click = {'x': box['x'] + box['w'] / 2, 'y': box['y'] + box['h'] / 2}
    for label, kwargs in (('navigation', {'selector': '#cached'}), ('popup', popup_click)):
        count = tab.control.refused[0]
        click = act(sid, action='click', **kwargs, **_identity(observation))
        assert click.status_code in (200, 403), click.json
        _wait(lambda: tab.control.refused[0] > count, f'no request-stage refusal for {label}')
        assert tab.control.refused[1] == outside + '/cached'
    _wait(lambda: _raw_targets(session).keys() == before, 'blocked popup stayed open')
    assert page.call('Page.getFrameTree')['frameTree']['frame']['url'] == base + '/worker-launch'

    # The cached script increments a shared counter if it reaches a renderer,
    # even if a later navigation or tab close would hide it from the frame tree.
    root.call('Page.navigate', {'url': outside + '/cached'})
    _wait(lambda: evaluate(root, 'document.title') == 'Cached document', 'dashboard lost worker access')
    assert evaluate(root, 'localStorage.cachedVisits') == '2'
    assert not any(path == '/cached' for _, _, path in seen)


def test_attended_edit_stays_bound_when_focus_moves(pane, site, monkeypatch):
    client, session = pane
    base, _, _ = site
    monkeypatch.setitem(state.CONFIG, 'browser_unattended_operate_enabled', False)
    monkeypatch.setattr(controls, 'classify_caller', lambda *_: (False, 'manual', 'lease-probe'))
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
