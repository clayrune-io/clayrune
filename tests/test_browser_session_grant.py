"""Chat grant approval, lease enforcement and lifecycle with isolated fixtures."""
import json
import queue
from socket import AF_INET, AF_INET6
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil
import pytest
from flask import Flask, request

from mc import browser_agent_tabs, browser_first_paint_hold, browser_operate, browser_operate_auth
from mc import browser_cdp_requests as cdp
from mc import browser_page_controls as controls, browser_session_grant as grants
from mc import browser_route_access, browser_stream, caller_attribution, state
from mc.blueprints import browser_act_routes, browser_routes as br, browser_session_grant_routes, local_auth
from mc.blueprints import browser_screenshot_routes
from mc.browser_control_lease import DocumentGuard
from mc.browser_zoom import Zoom

ENDPOINT = '/api/browser/profiles/main/session-grants'
LIST_ENDPOINT = ENDPOINT + '/list'
PASSCODE = 'fixture-passcode'
HUMAN = {'Origin': 'http://localhost:5199'}
ROUTER = '192.168.86.1'
IPV6_ROUTER = 'fd12:3456::1'
OWN_V4 = '192.168.86.222'
OWN_V6 = 'fd12:3456::222'


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path))
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    monkeypatch.setattr(browser_operate_auth, '_verifier', None)
    monkeypatch.setattr(browser_operate_auth, '_cookie_secret', '')
    browser_operate.revoke_all()
    local_auth._local_auth_set_passcode(PASSCODE)
    monkeypatch.setattr(grants, '_grants', {})
    manual = {'trigger_type': 'manual', 'status': 'running', 'project_id': 'mc',
              'proc': Mock(pid=4000, poll=Mock(return_value=None)),
              'character': {'agent_name': 'Dave'}, 'incognito': True, 'task': 'private prompt'}
    sessions = {'manual': manual, 'other': dict(manual)}
    pane = {'session_id': 'pane', 'status': 'running', 'profile': 'main',
            'cdp': object(), 'tabs': {}, 'cmd_queue': queue.Queue()}
    monkeypatch.setattr(state, 'browser_sessions', {'pane': pane})
    monkeypatch.setattr(br, 'browser_sessions', state.browser_sessions)
    monkeypatch.setattr(br, '_own_remote_access_hostname', lambda: 'this-clayrune.invalid')
    profiles = tmp_path / 'browser_profiles_named'
    (profiles / 'main').mkdir(parents=True)
    monkeypatch.setattr(br, '_named_profiles_root', lambda: str(profiles))
    monkeypatch.setattr(browser_agent_tabs, '_tabs', {})
    locals_ = [OWN_V4, OWN_V6 + '%adapter']
    monkeypatch.setattr(psutil, 'net_if_addrs', lambda: {'test': [
        SimpleNamespace(address=ip, family=AF_INET6 if ':' in ip else AF_INET) for ip in locals_
    ]})

    def attribution(*args, **kwargs):
        owner = request.headers.get('X-Test-Caller')
        if owner:
            proc = state.agent_sessions.get(owner, {}).get('proc')
            return caller_attribution.Attribution(caller_attribution.ATTRIBUTED,
                                                  session_id=owner, pid=getattr(proc, 'pid', None))
        return caller_attribution.Attribution(caller_attribution.UNATTRIBUTED)

    real_attribution = caller_attribution.request_attribution
    monkeypatch.setattr(caller_attribution, 'request_attribution', attribution)
    app = Flask(__name__)
    app.register_blueprint(browser_session_grant_routes.bp)
    app.register_blueprint(browser_act_routes.bp)
    app.register_blueprint(browser_screenshot_routes.bp)
    app.register_blueprint(br.bp)
    with patch.dict(state.agent_sessions, sessions, clear=True):
        yield SimpleNamespace(client=app.test_client(), pane=pane,
                              sessions=state.agent_sessions, local=locals_, profiles=profiles,
                              real_attribution=real_attribution)
    browser_operate.revoke_all()


def _approve(env, *, sid='manual', hosts=None, passcode=PASSCODE, headers=HUMAN):
    return env.client.post(ENDPOINT, headers=headers, json={
        'agent_session_id': sid, 'hosts': [ROUTER, IPV6_ROUTER] if hosts is None else hosts,
        'passcode': passcode,
    })


def _act(env, url, *, owner='manual', sid='pane'):
    return env.client.post('/api/browser/act', headers={'X-Test-Caller': owner}, json={
        'session_id': sid, 'action': 'navigate', 'url': url, 'agent_session_id': 'manual',
    })


def _list(env, headers=HUMAN, passcode=PASSCODE):
    return env.client.post(LIST_ENDPOINT, headers=headers, json={'passcode': passcode})


def _revoke(env, headers=HUMAN, passcode=PASSCODE):
    return env.client.delete(ENDPOINT + '/manual', headers=headers, json={'passcode': passcode})


@pytest.mark.parametrize('host', [
    'localhost', 'localhost.', 'device', 'device.local', 'example.com',
    '127.0.0.1', '127.42.17.8', '::1', '::ffff:127.42.17.8',
    '0.0.0.0', '::', '::ffff:0.0.0.0',
    '169.254.10.4', 'fe80::1', 'fe80::1%eth0', '::ffff:169.254.10.4',
    OWN_V4, OWN_V6, '::ffff:' + OWN_V4,
    '192.168.086.1', '0xc0a85601', '3232257537', '192.168.86.1.',
    'http://' + ROUTER, ROUTER + ':80', ROUTER + '/path', 'this-clayrune.invalid',
])
def test_refused_hosts_do_not_spend_a_passcode_guess(env, host):
    assert _approve(env, hosts=[host], passcode='bad').status_code == 400
    assert not local_auth._LOCAL_AUTH_FAILS
    assert not grants.list_live('main')


@pytest.mark.parametrize('trigger,status', [
    ('schedule', 'completed'), ('dispatch', 'idle'), ('steward', 'running'),
    ('workflow', 'running'), ('hivemind', 'running'), (None, 'running'),
])
def test_only_manual_chats_are_listed_and_grantable(env, trigger, status):
    env.sessions['candidate'] = {'trigger_type': trigger, 'status': status}
    metadata = _list(env).json
    assert {chat['agent_session_id'] for chat in metadata['chats']} == {'manual', 'other'}
    assert metadata['chats'][0]['name'] == 'Dave'
    assert 'private prompt' not in str(metadata)
    assert _approve(env, sid='candidate').status_code == 403
    assert _approve(env, sid='unknown').status_code == 403
    assert not grants.list_live('main')


@pytest.mark.parametrize('status', ['completed', 'idle', 'stopped', 'error'])
def test_manual_chats_can_be_approved_between_turns(env, status):
    env.sessions['manual'].update(status=status, last_output_time=20)
    env.sessions['other'].update(status='running', last_output_time=30, incognito=False)
    env.sessions['third'] = dict(env.sessions['other'], last_output_time=10)
    metadata = _list(env).json
    assert [chat['agent_session_id'] for chat in metadata['chats']] == ['other', 'manual', 'third']
    assert metadata['chats'][1] == {
        'agent_session_id': 'manual', 'project_id': 'mc', 'name': 'Dave', 'incognito': True,
    }
    assert 'private prompt' not in str(metadata)
    assert _approve(env).status_code == 201
    assert grants.find('manual', 'main') is not None


def test_dashboard_proof_metadata_and_revoke(env):
    caller = {**HUMAN, 'X-Test-Caller': 'manual'}
    assert _approve(env, headers=caller).json['error'] == 'human_only'
    assert _list(env, headers=caller).status_code == 403
    assert _approve(env, passcode='wrong').json['error'] == 'bad_passcode'
    approved = _approve(env, hosts=[ROUTER, '[FD12:3456:0::1]', ROUTER])
    assert approved.status_code == 201
    grant = approved.json['grant']
    assert grant['hosts'] == [ROUTER, IPV6_ROUTER]
    assert set(grant) == {'agent_session_id', 'profile', 'hosts', 'expires_at'}
    assert _list(env).json['grants'] == [grant]
    assert grants.find('manual', 'other-profile') is None
    assert grants.find('other', 'main') is None
    assert _revoke(env, headers=caller).status_code == 403
    assert _revoke(env).json == {'ok': True}
    assert grants.find('manual', 'main') is None


def test_unresolved_dashboard_caller_needs_proof_to_list_or_revoke(env, monkeypatch):
    grant = grants.issue('manual', 'main', [ROUTER])
    monkeypatch.setattr(caller_attribution, 'request_attribution', lambda *_:
                        caller_attribution.Attribution(caller_attribution.UNAVAILABLE))
    denied = _list(env, passcode='wrong')
    assert denied.status_code == 403 and denied.json == {'error': 'bad_passcode'}
    assert env.client.get(ENDPOINT, headers=HUMAN).status_code == 405
    assert _revoke(env, passcode='wrong').status_code == 403
    assert grant.current()
    for sid in ('manual', 'absent'):
        assert _approve(env, sid=sid, passcode='wrong').json == {'error': 'bad_passcode'}


def test_grant_expiry_and_new_approval(env, monkeypatch):
    now = 100.0
    monkeypatch.setattr(grants, 'monotonic', lambda: now)
    first = grants.issue('manual', 'main', [ROUTER])
    second = grants.issue('manual', 'main', [ROUTER])
    assert not first.current()
    now += 4 * 60 * 60 - 1
    assert second.current()
    now += 1
    assert not second.current() and grants.list_live('main') == []


def test_stopping_a_turn_keeps_the_registered_chats_grant(env):
    from mc.blueprints.agent_routes import _stop_session

    session = env.sessions['manual']
    session.update(proc=None, log_lines=[])
    grant = grants.issue('manual', 'main', [ROUTER])
    assert _stop_session(session, 'manual') is None
    assert session['status'] == 'stopped'
    assert grants.find('manual', 'main') is grant


@pytest.mark.parametrize('change', ['remove', 'replace', 'change_trigger'])
def test_grant_ends_when_registered_manual_session_is_lost(env, change):
    active = grants.issue('manual', 'main', [ROUTER])
    if change == 'remove':
        del env.sessions['manual']
    elif change == 'replace':
        env.sessions['manual'] = dict(env.sessions['manual'])
    else:
        env.sessions['manual']['trigger_type'] = 'dispatch'
    assert not active.current()
    assert grants.find('manual', 'main') is None
    assert grants.list_live('main') == []


@pytest.mark.parametrize('url', [
    'http://127.42.17.8', 'https://[::1]/', 'http://0.0.0.0', 'https://[::]',
    'http://169.254.10.4', 'http://[fe80::1]', f'http://{OWN_V4}:8080', f'http://[{OWN_V6}]',
    'https://localhost', f'http://[::ffff:{OWN_V4}]', 'https://this-clayrune.invalid',
])
def test_protected_destinations_fail_at_use_time_even_if_stored(env, url):
    from dataclasses import replace

    active = grants.issue('manual', 'main', [ROUTER])
    if address := grants.url_ip(url):
        # Exercise use-time policy independently of issuance validation.
        active = replace(active, hosts=(address,))
        grants._grants[('manual', 'main')] = active
    assert active.current()
    assert not active.allows(url)


def test_own_origin_and_changing_interfaces_fail_closed(env, monkeypatch):
    monkeypatch.setattr(br, '_is_clayrune_own_origin', lambda url: url.startswith(f'http://{ROUTER}'))
    assert _approve(env, hosts=[ROUTER]).status_code == 400
    monkeypatch.setattr(br, '_is_clayrune_own_origin', lambda url: False)
    active = grants.issue('manual', 'main', [ROUTER])
    assert active.allows(f'http://{ROUTER}')
    monkeypatch.setattr(br, '_is_clayrune_own_origin', lambda url: url.endswith(':5199'))
    assert not active.allows(f'http://{ROUTER}:5199')
    env.local.append(ROUTER)
    assert not active.allows(f'https://{ROUTER}')
    env.local.remove(ROUTER)
    monkeypatch.setattr(psutil, 'net_if_addrs', Mock(side_effect=OSError('unavailable')))
    assert not active.allows(f'http://{ROUTER}')
    monkeypatch.setattr(caller_attribution, '_load_psutil', lambda: None)
    assert not active.allows(f'http://{ROUTER}')


@pytest.mark.parametrize('url', [
    'http://192.168.86.2', 'https://[fd12:3456::2]', 'https://router.local',
    'file://192.168.86.1', 'ftp://192.168.86.1', 'http://192.168.86.1@127.0.0.1',
    'http://user@192.168.86.1', 'http://192.168.86.1\\@192.168.86.2',
    'http://[fd12:3456::1]junk:80', 'http://192.168.86.1:bad', 'http://%31%39%32.168.86.1',
])
def test_exact_ip_and_scheme_matching(env, url):
    grant = grants.issue('manual', 'main', [ROUTER, IPV6_ROUTER])
    assert grant.allows(f'http://{ROUTER}:8080/path')
    assert grant.allows(f'https://{ROUTER}/')
    assert grant.allows('http://[FD12:3456:0000:0:0:0:0:1]:88/')
    assert grant.allows(f'https://[{IPV6_ROUTER}]')
    assert not grant.allows(url)


@pytest.fixture
def frames(env, monkeypatch):
    current = {}
    commands = []

    def open_tab(tab, url):
        tab.target_id = tab.handle + '-target'
        current[tab.target_id] = {'url': 'about:blank', 'loaderId': 'blank', 'id': 'root'}
        tab.pane['tabs'][tab.target_id] = {}

    class FakePage:
        def __init__(self, pane, target_id, *, lease=None, **kwargs):
            self.id = target_id
            self.lease = lease

        def for_document(self, *args, **kwargs):
            return self

        def call(self, method, params=None):
            if self.lease:
                self.lease.require_current()
            commands.append((method, params))
            if method == 'Page.navigate':
                current[self.id] = {'url': params['url'], 'loaderId': 'loaded', 'id': 'root'}
                return {}
            if method == 'Page.getFrameTree':
                return {'frameTree': {'frame': current[self.id]}}
            if method == 'Page.createIsolatedWorld':
                return {'executionContextId': 1}
            if method == 'Runtime.evaluate':
                return {'result': {'value': {'previous_value': '', 'value': ''}}}
            raise AssertionError(method)

    monkeypatch.setattr(browser_agent_tabs.AgentTab, 'open', open_tab)
    monkeypatch.setattr(controls, 'PanePage', FakePage)
    monkeypatch.setattr(controls, 'input_scale', lambda *args: 1)
    return commands


def test_http_uses_the_chat_lease_with_operate_off(env, frames, monkeypatch):
    log = Mock()
    monkeypatch.setattr(br, '_log', log)
    url = f'http://{ROUTER}/'
    refused = _act(env, url)
    assert refused.status_code == 403 and grants.GUIDANCE in refused.json['guidance']
    assert _approve(env).status_code == 201
    response = _act(env, url)
    assert response.status_code == 200, response.json
    assert response.json['url_after'] == url
    sid = response.json['session_id']
    tab = browser_agent_tabs.get_tab(sid)
    assert tab.pane is env.pane and tab.owner == 'manual'
    assert tab.control.grant is grants.find('manual', 'main')
    assert any('action=act:navigate outcome=ok grant=session' in call.args[0]
               for call in log.call_args_list)
    assert _act(env, f'https://[{IPV6_ROUTER}]/', sid=sid).json['session_id'] == sid
    acted = env.client.post('/api/browser/act', headers={'X-Test-Caller': 'manual'}, json={
        'session_id': sid, 'action': 'click', 'selector': 'button',
        'target_id': tab.target_id, 'document_id': 'loaded',
    })
    assert acted.status_code == 200, acted.json
    count = len([method for method, _ in frames if method == 'Page.navigate'])
    assert _act(env, 'http://192.168.86.2', sid=sid).status_code == 403
    assert _act(env, url, owner='other', sid=sid).status_code == 404
    for trigger in ('dispatch', 'schedule', 'steward', 'workflow'):
        env.sessions[trigger] = {'trigger_type': trigger, 'status': 'running'}
        assert _act(env, url, owner=trigger).json['error'] == 'unattended_operate_disabled'
    assert count == len([method for method, _ in frames if method == 'Page.navigate'])
    browser_operate.set_enabled(True)
    browser_operate.set_domains('main', ['allowed.test'])
    assert _act(env, url, owner='dispatch').status_code == 400
    assert _revoke(env).status_code == 200
    assert _act(env, url, sid=sid).json['error'] == 'lease_ended'
    assert not tab.control.alive()


def test_http_grant_survives_a_completed_turn(env, frames):
    session = env.sessions['manual']
    session['status'] = 'completed'
    approved = _approve(env)
    assert approved.status_code == 201
    grant = grants.find('manual', 'main')

    session['status'] = 'running'
    url = f'http://{ROUTER}/'
    first = _act(env, url)
    assert first.status_code == 200, first.json
    tab_id = first.json['session_id']

    session['status'] = 'completed'
    assert _list(env).json['grants'] == [approved.json['grant']]
    session['status'] = 'running'
    resumed = _act(env, url, sid=tab_id)
    assert resumed.status_code == 200, resumed.json
    assert resumed.json['session_id'] == tab_id
    assert grants.find('manual', 'main') is grant


def test_managed_launch_reuses_the_existing_pane(env, frames, monkeypatch):
    monkeypatch.setattr(br, '_session_using_profile', lambda profile: env.pane if profile == 'main' else None)
    assert _approve(env).status_code == 201
    response = env.client.post('/api/browser/launch', headers={'X-Test-Caller': 'manual'},
                               json={'url': f'http://{ROUTER}/', 'profile': 'main'})
    assert response.status_code == 200, response.json
    assert browser_agent_tabs.get_tab(response.json['session_id']).pane is env.pane


def test_embedded_and_document_requests_share_the_lease_policy(env, frames):
    assert _approve(env).status_code == 201
    sid = _act(env, f'http://{ROUTER}/').json['session_id']
    lease = browser_agent_tabs.get_tab(sid).control
    access = controls.PageAccess(True, 'act', 'manual', attended=True, chat_cli=True)
    access.bind(env.pane)
    assert access.guarded and not access.unattended
    access.check_embedded(f'http://{ROUTER}/frame')
    with pytest.raises(controls.PageError, match='child frame'):
        access.check_embedded('http://192.168.86.2/frame')

    sent = []
    guard = DocumentGuard(env.pane, Mock(send=lambda msg: sent.append(json.loads(msg))))
    guard.attached({'params': {'targetInfo': {'targetId': 'test-target', 'type': 'page'},
                               'sessionId': 'cdp-session'}}, lease, True)
    event = {'method': 'Fetch.requestPaused', 'sessionId': 'cdp-session', 'params': {
        'resourceType': 'Document', 'requestId': 'req', 'request': {'url': f'http://{ROUTER}/frame'},
    }}
    guard.event(event)
    assert sent[-1]['method'] == 'Fetch.continueRequest'
    env.local.append(ROUTER)
    guard.event(event)
    assert sent[-1]['method'] == 'Fetch.failRequest'
    from mc.browser_lease_network import _document_policy
    policy = _document_policy((), lease.literal_hosts())
    assert f'http://{ROUTER}:*' in policy and f'https://[{IPV6_ROUTER}]:*' in policy
    assert '*.' not in policy


def test_chat_grant_accepts_cli_root_and_refuses_job_root(env, frames, monkeypatch):
    from tests.test_caller_attribution import FakePsutil, _conn

    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    env.sessions['other']['proc'] = None
    cli_pid = env.sessions['manual']['proc'].pid
    job_pid = 5000
    job = {'session_id': 'manual', 'type': 'agent_job', 'proc': Mock(poll=Mock(return_value=None))}
    ps = FakePsutil(conns=[_conn(51001, 5199, 4100), _conn(51002, 5199, 5100)],
                    parents={4100: [cli_pid, 1], 5100: [job_pid, 1]})
    ps.net_if_addrs = psutil.net_if_addrs
    monkeypatch.setattr(caller_attribution, '_load_psutil', lambda: ps)
    grants.issue('manual', 'main', [ROUTER])

    def navigate(port, sid):
        return env.client.post('/api/browser/act', json={
            'session_id': sid, 'action': 'navigate', 'url': f'http://{ROUTER}/',
        }, environ_overrides={'REMOTE_PORT': str(port), 'SERVER_PORT': '5199'})

    with patch.dict(state.tracked_processes, {job_pid: job}, clear=True):
        owner_call = navigate(51001, 'pane')
        assert owner_call.status_code == 200, owner_call.json
        tab_id = owner_call.json['session_id']
        before = list(frames)
        assert navigate(51002, 'pane').status_code == 403
        denied = navigate(51002, tab_id)
        assert denied.status_code == 403 and denied.json['error'] == 'chat_cli_required'
        assert frames == before
        stop = env.client.post('/api/browser/stop', json={'session_id': tab_id},
                               environ_overrides={'REMOTE_PORT': '51002', 'SERVER_PORT': '5199'})
        assert stop.status_code == 403
        assert browser_agent_tabs.get_tab(tab_id).control.alive()


@pytest.mark.parametrize(('path', 'payload'), [
    ('screenshot', {}),
    ('act', {'action': 'click', 'selector': 'button', 'document_id': 'loaded'}),
])
def test_visible_control_tab_remains_owner_bound(env, frames, path, payload):
    grants.issue('manual', 'main', [ROUTER])
    owner_call = _act(env, f'http://{ROUTER}/')
    assert owner_call.status_code == 200, owner_call.json
    tab = browser_agent_tabs.get_tab(owner_call.json['session_id'])
    env.pane['active_target_id'] = tab.target_id
    env.pane['tabs'][tab.target_id]['agent_control'] = True
    if path == 'act':
        payload = {**payload, 'target_id': tab.target_id}
    before = list(frames)
    denied = env.client.post('/api/browser/' + path, headers={'X-Test-Caller': 'other'},
                             json={'session_id': 'pane', **payload})
    assert denied.status_code == 403 and denied.json['error'] == 'control_lease_required'
    assert frames == before
    if path == 'act':
        owned = env.client.post('/api/browser/act', headers={'X-Test-Caller': 'manual'},
                                json={'session_id': 'pane', **payload})
        assert owned.status_code == 200, owned.json


@pytest.mark.parametrize('method', ['Input.dispatchMouseEvent', 'Runtime.evaluate'])
def test_queued_input_rechecks_the_page_address_at_send(env, method):
    grant = grants.issue('manual', 'main', [ROUTER])
    tab = browser_agent_tabs.control_tab(env.pane, 'manual', grant)
    env.pane['tabs']['leased'] = {'session_id': 'cdp-session', 'loader_id': 'doc', 'url': f'http://{ROUTER}/'}
    reader = cdp.ReaderRequests(env.pane, Mock(), Mock())
    send = Mock(return_value=1)
    allowed = cdp._Request('leased', method, {}, cdp.monotonic() + 8, False,
                           document_id='doc', lease=tab.control)
    blocked = cdp._Request('leased', method, {}, cdp.monotonic() + 8, False,
                           document_id='doc', lease=tab.control)
    reader.dispatch(allowed, send)
    assert 1 in reader.pending
    env.local.append(ROUTER)
    reader.dispatch(blocked, send)
    with pytest.raises(cdp.AddressBlocked):
        blocked.reply.result()
    send.assert_called_once()


def test_forgetting_a_profile_clears_its_chat_grants(env, monkeypatch):
    from mc import browser_agent_read

    monkeypatch.setattr(br, '_profile_dir_locked', lambda _: False)
    env.pane['status'] = 'stopped'
    directory = env.profiles / 'main'
    (env.profiles / 'secondary').mkdir()
    grant = grants.issue('manual', 'main', [ROUTER])
    second = grants.issue('other', 'main', [ROUTER])
    unaffected = grants.issue('manual', 'secondary', [ROUTER])
    browser_agent_read.set_policy('main', True, ['allowed.test'])

    forgotten = env.client.delete('/api/browser/profiles/Main', headers=HUMAN)
    assert forgotten.status_code == 200, forgotten.json
    assert not directory.exists()
    directory.mkdir()
    assert not grant.current() and not second.current()
    assert grants.list_live('main') == []
    assert unaffected.current()
    assert not browser_agent_read.get_policy('main')['enabled']


@pytest.mark.parametrize('observe_missing', [False, True])
def test_deleted_profile_keeps_its_grant_ended_when_recreated(env, observe_missing):
    from mc import desk_oauth_profile

    env.pane['status'] = 'stopped'
    url = f'http://{ROUTER}/'
    grant = grants.issue('manual', 'main', [ROUTER])
    assert grant.current() and grant.allows(url)
    assert desk_oauth_profile.forget('main')
    if observe_missing:
        assert not grant.current() and not grant.allows(url)
    (env.profiles / 'main').mkdir()
    assert not grant.current() and not grant.allows(url)
    assert grants.list_live('main') == []
    replacement = grants.issue('manual', 'main', [ROUTER])
    assert replacement.allows(url) and not grant.allows(url)


def _visible_chat_grant(env, frames):
    grants.issue('manual', 'main', [ROUTER])
    opened = _act(env, f'http://{ROUTER}/')
    assert opened.status_code == 200, opened.json
    tab = browser_agent_tabs.get_tab(opened.json['session_id'])
    DocumentGuard(env.pane, Mock()).attached({'params': {
        'sessionId': 'cdp-lease', 'targetInfo': {'type': 'page', 'targetId': tab.target_id},
    }}, tab.control, True)
    return tab.target_id


@pytest.mark.parametrize('route', ['stream', 'frames', 'input'])
def test_dashboard_requires_resolved_caller_only_on_visible_chat_grant(env, frames, monkeypatch, route):
    target = _visible_chat_grant(env, frames)
    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    payload = {'session_id': 'pane', 'type': 'text', 'text': 'test'}

    def request_route(**kwargs):
        if route == 'input':
            return env.client.post('/api/browser/input', json=payload, headers=HUMAN, **kwargs)
        return env.client.get(f'/api/browser/{route}?session_id=pane', headers=HUMAN, **kwargs)

    env.pane['active_target_id'] = target
    with patch.dict(state.tracked_processes, clear=True):
        denied = request_route()
        assert denied.status_code == 403 and denied.json['error'] == 'caller_unknown'
        assert env.pane['cmd_queue'].empty()
        dashboard = request_route(environ_overrides={'REMOTE_ADDR': '192.0.2.9'})
        assert dashboard.status_code == 200
        dashboard.close()

        env.pane['active_target_id'] = 'human'
        allowed = request_route()
        assert allowed.status_code == 200
        allowed.close()


@pytest.mark.parametrize('route', ['stream', 'frames'])
@pytest.mark.parametrize('switch_away', [False, True])
def test_unresolved_open_stream_never_sends_chat_grant_frames(env, frames, monkeypatch, route, switch_away):
    target = _visible_chat_grant(env, frames)
    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    env.pane['active_target_id'] = 'human'
    with patch.dict(state.tracked_processes, clear=True):
        response = env.client.get(f'/api/browser/{route}?session_id=pane', headers=HUMAN)
    assert response.status_code == 200
    # A captured grant frame remains protected even if tab focus moves before delivery.
    env.pane.update(active_target_id='human' if switch_away else target,
                    frame_seq=1, frame=browser_stream.ChatGrantFrame('cHJpdmF0ZQ=='))
    body = b''.join(response.response)
    assert b'cHJpdmF0ZQ==' not in body and b'private' not in body
    response.close()


def test_unresolved_dashboard_navigation_is_rechecked_after_first_paint(env, frames, monkeypatch):
    target = _visible_chat_grant(env, frames)
    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    env.pane['active_target_id'] = 'human'
    url = 'https://example.test/'
    with patch.dict(state.tracked_processes, clear=True):
        response = env.client.post('/api/browser/input', headers=HUMAN, json={
            'session_id': 'pane', 'type': 'navigate', 'url': url,
        })
    assert response.status_code == 200
    queued = env.pane['cmd_queue'].get_nowait()
    command = browser_route_access.dashboard_command(env.pane, *queued)
    assert command == ('Page.navigate', {'url': url})
    browser_first_paint_hold.arm(env.pane, 1, [])
    assert browser_first_paint_hold.defer(env.pane, *command, queued=queued)
    env.pane['active_target_id'] = target
    assert browser_route_access.dashboard_command(env.pane, *queued) is None
    [deferred] = browser_first_paint_hold.release(env.pane, 2, 'frame')
    assert browser_route_access.dashboard_command(env.pane, *deferred) is None


@pytest.mark.parametrize('endpoint', ['launch', 'selection'])
def test_visible_chat_grant_reuse_and_copy_require_resolved_dashboard(env, frames, monkeypatch, endpoint):
    target = _visible_chat_grant(env, frames)
    pane = env.pane
    pane.update(active_target_id=target, url='https://original.example.test/')
    dest = 'https://destination.example.test/'
    selection = Mock(return_value={'result': {'value': 'fixture selection'}})
    monkeypatch.setattr(br.PanePage, 'call', selection)
    monkeypatch.setattr(br, '_find_chromium', lambda: 'fixture')
    monkeypatch.setattr(br, '_import_ws', lambda: True)
    payload = ({'profile': 'main', 'url': dest} if endpoint == 'launch'
               else {'session_id': 'pane', 'target_id': target})
    monkeypatch.setattr(caller_attribution, 'request_attribution', lambda *a:
                        caller_attribution.Attribution(caller_attribution.UNAVAILABLE))

    response = env.client.post(f'/api/browser/{endpoint}', json=payload, headers=HUMAN)
    assert response.status_code == 403
    assert response.json['error'] == 'caller_unknown'
    assert pane['url'] == 'https://original.example.test/'
    assert pane['cmd_queue'].empty()
    selection.assert_not_called()

    # A tunnel terminates on loopback. Resolve its connector outside the chat
    # process tree through the normal request-attribution path.
    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    monkeypatch.setattr(caller_attribution, '_owner_pid_system_wide', lambda _ps, peer, port:
                        7000 if (peer, port) == (51234, 5199) else None)
    monkeypatch.setattr(caller_attribution, 'parent_pids', lambda _ps, _proc: [])
    monkeypatch.setattr(psutil, 'Process', lambda pid: SimpleNamespace(
        pid=pid, environ=lambda: {}))
    response = env.client.post(f'/api/browser/{endpoint}', json=payload,
                               headers={'Origin': 'https://phone.example.test', 'Sec-Fetch-Site': 'same-origin'},
                               environ_overrides={'REMOTE_PORT': '51234', 'SERVER_PORT': '5199'})
    assert response.status_code == 200
    if endpoint == 'launch':
        assert response.json['reused'] and response.json['url'] == dest
        assert pane['cmd_queue'].get_nowait() == ('Page.navigate', {'url': dest})
    else:
        assert response.json == {'text': 'fixture selection'}
        selection.assert_called_once()


def test_unresolved_profile_reuse_rechecks_visibility_in_reader(env, frames, monkeypatch):
    target = _visible_chat_grant(env, frames)
    env.pane.update(active_target_id='human', url='https://original.example.test/')
    monkeypatch.setattr(br, '_find_chromium', lambda: 'fixture')
    monkeypatch.setattr(br, '_import_ws', lambda: True)
    monkeypatch.setattr(caller_attribution, 'request_attribution', env.real_attribution)
    with patch.dict(state.tracked_processes, clear=True):
        response = env.client.post('/api/browser/launch', headers=HUMAN, json={
            'profile': 'main', 'url': 'https://destination.example.test/',
        })
    assert response.status_code == 200
    queued = env.pane['cmd_queue'].get_nowait()
    assert browser_route_access.dashboard_command(env.pane, *queued)[0] == 'Page.navigate'
    env.pane['active_target_id'] = target
    assert browser_route_access.dashboard_command(env.pane, *queued) is None
    assert env.pane['url'] == 'https://original.example.test/'


@pytest.mark.parametrize('switch_tab, grant_appears', [(True, False), (False, True), (False, False)])
def test_zoom_metrics_answer_stays_with_its_origin(env, frames, monkeypatch, switch_tab, grant_appears):
    target = _visible_chat_grant(env, frames)
    pane = env.pane
    pane['active_target_id'] = 'human' if switch_tab or grant_appears else target
    status = caller_attribution.UNAVAILABLE if switch_tab or grant_appears else caller_attribution.UNATTRIBUTED
    monkeypatch.setattr(caller_attribution, 'request_attribution', lambda *a:
                        caller_attribution.Attribution(status))
    response = env.client.post('/api/browser/input', headers={'Origin': 'https://phone.example.test'},
                               json={'session_id': 'pane', 'type': 'zoom', 'scale': 2, 'x': 100, 'y': 100})
    assert response.status_code == 200
    _, data = browser_route_access.dashboard_command(pane, *pane['cmd_queue'].get_nowait())
    send = Mock(return_value=1)
    zoom = Zoom(pane, (br.VIEW_W, br.VIEW_H))
    starting_sid = 'human-cdp' if switch_tab or grant_appears else 'lease-cdp'
    zoom.request(data, send, starting_sid)
    send.assert_called_once()
    assert send.call_args.args[0] == 'Page.getLayoutMetrics'

    if switch_tab:
        pane['active_target_id'] = target
    if grant_appears:
        pane['chat_grant_targets'].add('human')
    send.reset_mock()
    zoom.answer({'id': 1, 'result': {'cssVisualViewport': {'scale': 1}}}, send,
                'lease-cdp' if switch_tab else starting_sid)
    if switch_tab or grant_appears:
        send.assert_not_called()
    else:
        assert [call.args[0] for call in send.call_args_list] == [
            'Emulation.setPageScaleFactor', 'Input.dispatchMouseEvent']
        assert all(call.kwargs['session_id'] == 'lease-cdp' for call in send.call_args_list)


def test_queued_zoom_settle_probe_cannot_follow_a_tab_switch():
    pane = {'active_target_id': 'human', 'cmd_queue': queue.Queue(), 'chat_grant_targets': {'leased'}}
    zoom = Zoom(pane, (br.VIEW_W, br.VIEW_H))
    send = Mock(return_value=1)
    zoom.request({'scale': 2, 'x': 100, 'y': 100, 'target_id': 'human', 'unresolved': True}, send, 'human-cdp')
    zoom.answer({'id': 1, 'result': {'cssVisualViewport': {'scale': 1}}}, send, 'human-cdp')
    zoom.settle({'pageScaleFactor': 2}, 'human-cdp')
    method, params = pane['cmd_queue'].get_nowait()
    assert method == '_zoom_probe'

    pane['active_target_id'] = 'leased'
    send.reset_mock()
    zoom.probe(params['prediction'], send, 'lease-cdp')
    send.assert_not_called()
