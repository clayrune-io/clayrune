"""Compare real Chrome input and control-lease actions on a local HTTPS site."""

from itertools import islice
import json
import os
import subprocess
import urllib.error
import urllib.request

import pytest

from mc import browser_action_outcome as outcomes
from mc import browser_agent_read as policy, browser_agent_tabs, browser_page_controls as controls, browser_stream
from mc.blueprints import browser_routes as br
from mc.browser_control_lease import DocumentGuard
from mc.browser_hidden_read import _Conn
from test_browser_control_lease_live import _identity, _raw_targets, _wait, pane, site


CASES = (
    'activation', 'immediate', 'awaited', 'opener', 'popup-off-list', 'iframe', 'iframe-off-list',
    'passkey', 'request', 'request-off-list', 'http-failure', 'wire-failure', 'noise',
)
PLAIN_RESULTS = dict(zip(CASES, (
    'true/true', 'opened', 'opened', 'returned', 'opened', 'framed', 'framed',
    'public-key', '200', '200', '503', 'TypeError', '503/503',
), strict=True))


def _register(pid, name):
    url = os.environ.get('MC_TEST_PROCESS_REGISTER_URL')
    if url:
        data = {'pid': pid, 'name': name, 'project_id': 'mission_control',
                'command': 'pytest isolated localhost browser action fixture'}
        req = urllib.request.Request(url, data=json.dumps(data).encode(),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=5) as response:
            assert response.status == 200


@pytest.fixture(autouse=True)
def register_pane_process(monkeypatch):
    monkeypatch.setattr(br, '_register_process',
                        lambda proc, **_: _register(proc.pid, 'Pane Chromium action fixture'))


@pytest.fixture
def plain(tmp_path, site):
    exe = br._find_chromium()
    ws = br._import_ws()
    if not exe or ws is None:
        pytest.skip('Chromium and websocket-client required')
    base, _, pin = site
    port = br._free_port()
    profile = tmp_path / 'plain'
    proc = subprocess.Popen([
        exe, '--headless=new', f'--remote-debugging-port={port}', '--no-first-run',
        '--no-proxy-server', '--host-resolver-rules=MAP *.test 127.0.0.1',
        f'--ignore-certificate-errors-spki-list={pin}', f'--user-data-dir={profile}',
        f"--ip-address-space-overrides=127.0.0.1:{base.rsplit(':', 1)[1]}=public",
        'about:blank',
    ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    page = browser = None
    try:
        _register(proc.pid, 'Plain Chromium action fixture')

        def read_debug(path):
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/{path}', timeout=1) as response:
                    return json.load(response)
            except urllib.error.URLError:
                return None

        targets = _wait(lambda: read_debug('list'), 'plain Chromium did not start')
        target = next(t for t in targets if t['type'] == 'page')
        page = _Conn(ws.create_connection(target['webSocketDebuggerUrl'], suppress_origin=True, timeout=5))
        info = read_debug('version')
        assert info is not None
        print(info['Browser'])
        browser = _Conn(ws.create_connection(info['webSocketDebuggerUrl'], suppress_origin=True, timeout=5))
        yield page, browser, target['id']
    finally:
        if page is not None:
            page.close()
        if browser is not None:
            browser.close()
        proc.terminate()
        proc.wait(timeout=10)


def _read(page, expression):
    value = page.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True})
    assert 'exceptionDetails' not in value, value
    return value['result'].get('value')


def _outcome(page, base, case, click, targets):
    url = f'{base}/action-page?case={case}'
    _wait(lambda: _read(page, f"location.href === {json.dumps(url)} && !!document.querySelector('button')"),
          f'fixture did not load: {case}')
    authenticator = None
    if case == 'passkey':
        page.call('WebAuthn.enable', {'enableUI': False})
        authenticator = page.call('WebAuthn.addVirtualAuthenticator', {'options': {
            'protocol': 'ctap2', 'transport': 'internal', 'hasResidentKey': True,
            'hasUserVerification': True, 'isUserVerified': True,
        }})['authenticatorId']
    try:
        return _clicked_outcome(page, case, click, targets)
    finally:
        if authenticator:
            page.call('WebAuthn.removeVirtualAuthenticator', {'authenticatorId': authenticator})
            page.call('WebAuthn.disable', {})


def _clicked_outcome(page, case, click, targets):
    response = click()
    if response is not None and response.status_code in (403, 409):
        assert response.json['error'] != 'stale', response.json
        return response.json['error']
    status = ''
    if response is not None and response.json.get('tab_changed'):
        assert response.status_code == 200 and response.json['ok'] is True
        assert response.json['url_after'] is None
        assert 'Observe the current tab' in response.json['guidance']
        status = ' (tab changed)'
    if case in ('iframe-off-list', 'opener', 'popup-off-list'):
        try:
            result = _wait(lambda: _read(page, 'window.outcome'), f'{case} no callback', timeout=2)
        except AssertionError:
            return 'no callback'
    else:
        result = _wait(lambda: _read(page, 'window.outcome'), f'{case} no result')
    if case in ('immediate', 'awaited', 'popup-off-list') and result == 'opened':
        try:
            _wait(lambda: any('/action-child?' in t.get('url', '') for t in targets().values()),
                  f'{case} popup did not navigate', timeout=2)
        except AssertionError:
            return 'popup did not navigate'
    return result + status


def _raw_click(page):
    for event in ('mousePressed', 'mouseReleased'):
        page.call('Input.dispatchMouseEvent', {'type': event, 'x': 65, 'y': 50,
                                                'button': 'left', 'clickCount': 1})


def _measure(mode, page, base, navigate, click, targets, cases=CASES):
    results = {}
    for case in cases:
        current_page = navigate(f'{base}/action-page?case={case}') or page
        results[case] = _outcome(current_page, base, case, click, targets)
        print(f'{mode} {case}: {results[case]}', flush=True)
    return results


def test_plain_chromium_actions(plain, site):
    page, browser, root = plain
    base, _, _ = site

    def targets():
        return {t['targetId']: t for t in browser.call('Target.getTargets')['targetInfos'] if t['type'] == 'page'}

    def navigate(url):
        for target in targets().keys() - {root}:
            browser.call('Target.closeTarget', {'targetId': target})
        assert 'errorText' not in page.call('Page.navigate', {'url': url})

    assert _measure('plain', page, base, navigate, lambda: _raw_click(page), targets) == PLAIN_RESULTS


def test_chromium_reports_same_signals_for_submit_and_tracking(plain, site, monkeypatch):
    page, _, _ = plain
    base, _, _ = site
    signals = []
    receive = page.conn.recv

    def observe():
        raw = receive()
        event = json.loads(raw)
        if event.get('method') == 'Network.requestWillBeSent':
            data = event['params']
            request = data['request']
            if request['url'] == base + '/action-http-failure':
                signals.append((request['method'], data['type'], data.get('hasUserGesture'), data['initiator']))
        return raw

    monkeypatch.setattr(page.conn, 'recv', observe)
    page.call('Network.enable', {})
    page.call('Page.navigate', {'url': base + '/action-page?case=noise'})
    assert _outcome(page, base, 'noise', lambda: _raw_click(page), dict) == '503/503'
    assert len(signals) == 2
    assert signals[0] == signals[1]
    print('submit and tracking shared method, resource type, user gesture and initiator:', signals[0][:3])


def test_pane_actions(pane, site, monkeypatch):
    client, session = pane
    for mode in ('pane', 'attended-selector', 'attended-coordinate'):
        results = _measure_pane(mode, client, session, site, monkeypatch)
        if mode == 'pane':
            assert results == PLAIN_RESULTS
        else:
            for case in ('iframe', 'passkey', 'request', 'http-failure', 'wire-failure'):
                assert results[case] == PLAIN_RESULTS[case]
        if mode == 'attended-selector':
            assert results['activation'] == 'false/true'
            for case in ('immediate', 'awaited', 'opener'):
                assert results[case].split(' (tab changed)')[0] == PLAIN_RESULTS[case]
        if mode.startswith('attended-'):
            assert any(results[case].endswith(' (tab changed)') for case in ('immediate', 'opener', 'popup-off-list'))


def test_click_refuses_an_old_document_before_dispatch(pane, site, monkeypatch):
    client, session = pane
    base, _, _ = site
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (False, 'dashboard', None))
    sid = session['session_id']
    page = controls.PanePage(session, session['root_target_id'])
    observed = client.post('/api/browser/elements', json={'session_id': sid})
    assert observed.status_code == 200, observed.json
    url = base + '/action-page?case=activation'
    page.call('Page.navigate', {'url': url})
    _wait(lambda: _read(page, f'location.href === {json.dumps(url)} && !!document.querySelector("button")'),
          'replacement document did not load')
    for point in ({'selector': '#confirm'}, {'x': 65, 'y': 50}):
        response = client.post('/api/browser/act', json={
            'session_id': sid, 'action': 'click', **_identity(observed.json), **point,
        })
        assert response.status_code == 409 and response.json['error'] == 'stale', response.json
        assert 'tab_changed' not in response.json
    assert _read(page, 'window.outcome') is None


def test_document_failure_notice_reaches_act_and_the_pane_stream(pane, site, monkeypatch):
    client, session = pane
    base, _, _ = site
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (False, 'dashboard', None))
    sid = session['session_id']
    page = controls.PanePage(session, session['root_target_id'])
    cursor = outcomes.checkpoint(session)
    stream = browser_stream.sse_gen(session)
    next(stream)  # start a viewer before the click
    notice = {'kind': 'navigation_http_error', 'host': 'allowed.test'}
    transport = {'kind': 'navigation_failed', 'host': 'allowed.test'}

    def click(case):
        url = base + '/action-page?case=' + case
        page.call('Page.navigate', {'url': url})
        _wait(lambda: _read(page, f'location.href === {json.dumps(url)} && !!document.querySelector("button")'),
              'fixture did not load')
        observed = client.post('/api/browser/elements', json={'session_id': sid})
        assert observed.status_code == 200, observed.json
        response = client.post('/api/browser/act', json={
            'session_id': sid, 'action': 'click', 'selector': '#confirm', **_identity(observed.json),
        })
        assert response.status_code == 200, response.json
        return response.json

    try:
        assert 'notices' not in click('document-failure')
        cursor, delivered = _wait(lambda: (data if (data := outcomes.notices_after(session, cursor))[1] else None),
                                  'no HTTP navigation notice')
        assert delivered == [notice]
        for message in islice(stream, 8):
            if '"action_notice"' in message:
                assert json.loads(message.removeprefix('data: ')) == {'action_notice': notice}
                break
        else:
            pytest.fail('the pane stream omitted the navigation notice')

        evaluate = controls.evaluate

        def observe_after_click(*args, **kwargs):
            result = evaluate(*args, **kwargs)
            if kwargs.get('user_gesture'):
                # Force the other event order without adding a wait to /act.
                _wait(lambda: outcomes.notices_after(session, cursor)[1], 'no transport failure notice')
            return result

        monkeypatch.setattr(controls, 'evaluate', observe_after_click)
        assert click('document-transport-failure')['notices'] == [transport]
    finally:
        stream.close()


def test_lease_actions(pane, site, monkeypatch):
    client, session = pane
    event = DocumentGuard.event
    popup_detaches = []

    def observe(guard, msg):
        params = msg.get('params', {})
        target = guard.targets.get(params.get('sessionId')) if msg.get('method') == 'Target.detachedFromTarget' else None
        natural_popup = target is not None and target.popup and not target.close_after
        event(guard, msg)
        if target is not None and natural_popup:
            popup_detaches.append(target.lease.stopped)

    monkeypatch.setattr(DocumentGuard, 'event', observe)
    cursor = outcomes.checkpoint(session)
    results = _measure_pane('lease', client, session, site, monkeypatch)
    print('lease stopped on popup detach:', popup_detaches)
    for case in ('immediate', 'awaited', 'iframe', 'request', 'http-failure', 'wire-failure', 'noise'):
        assert results[case] == PLAIN_RESULTS[case]
    _, seen, _ = site
    assert not any(host.split(':')[0] == 'outside.test' for _, host, _ in seen)
    assert results['request-off-list'] == 'TypeError'
    assert popup_detaches == [True]
    assert results['opener'] == 'lease_ended'
    _, notices = outcomes.notices_after(session, cursor)
    assert notices == [
        {'kind': 'popup_ended_lease', 'host': 'allowed.test'},
        {'kind': 'popup_blocked', 'host': 'outside.test'},
        {'kind': 'navigation_blocked', 'host': 'outside.test'},
    ]


def test_selected_lease_passkey(pane, site, monkeypatch):
    client, session = pane
    _measure_pane('lease-selected', client, session, site, monkeypatch, cases=('passkey',))


def _measure_pane(mode, client, session, site, monkeypatch, cases=CASES):
    base, _, _ = site
    human_target = session['root_target_id']
    pane_sid = sid = session['session_id']
    tab = None
    original_classify = controls.classify_caller
    leased = mode.startswith('lease')
    if leased:
        policy.set_operate_domains('test-profile', ['allowed.test', 'nested.test'])
    else:
        monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (False, 'dashboard', None))

    def post(route, **data):
        return client.post('/api/browser/' + route, json={'session_id': sid, **data})

    page = controls.PanePage(session, human_target, require_active=False)

    def targets():
        return _raw_targets(session)

    def navigate(url):
        nonlocal sid, tab
        if leased:
            if tab is not None:
                tab.close()
            sid = pane_sid
            result = post('act', action='navigate', url=url)
            assert result.status_code == 200, result.json
            sid = result.json['session_id']
            tab = browser_agent_tabs.get_tab(sid)
            assert tab and tab.target_id
            target_id = tab.target_id
            if mode == 'lease-selected':
                selected = client.post('/api/browser/tab', json={
                    'session_id': pane_sid, 'action': 'activate', 'target_id': target_id,
                })
                assert selected.status_code == 200, selected.json
                _wait(lambda: session['active_target_id'] == target_id, 'lease tab was not selected')
            return controls.PanePage(session, target_id, require_active=False)
        else:
            for target, info in targets().items():
                if info.get('openerId') == human_target and info['type'] == 'page':
                    reply = client.post('/api/browser/tab', json={
                        'session_id': sid, 'action': 'close', 'target_id': target,
                    })
                    assert reply.status_code == 200, reply.json
            _wait(lambda: session['active_target_id'] == human_target, 'pane did not return to fixture tab')
            assert 'errorText' not in page.call('Page.navigate', {'url': url})

    def click():
        if mode == 'pane':
            result = post('input', type='mouse', x=65, y=50)
        else:
            elements = post('elements')
            assert elements.status_code == 200, elements.json
            point = {'x': 65, 'y': 50} if mode == 'attended-coordinate' else {'selector': '#confirm'}
            result = post('act', action='click', **point, **_identity(elements.json))
        assert result.status_code in {200, 403, 409}, result.json
        return result

    try:
        return _measure(mode, page, base, navigate, click, targets, cases)
    finally:
        if tab is not None:
            tab.close()
        monkeypatch.setattr(controls, 'classify_caller', original_classify)
