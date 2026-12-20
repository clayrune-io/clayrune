"""`PUT /api/config` must refuse an unattended caller — F5 of
docs/_review/2026-09-10_security.md: every key in `_CONFIG_EDITABLE_KEYS`
(`agent_permission_mode`, `exploration_readback_enabled`, `scheduler_paused`,
...) is an operator knob the Settings UI exposes, enforced only by "nothing
but the SPA calls this route" — the same unauthenticated localhost surface
every dispatched agent shares.

Same fixture shape as tests/test_settings_routes.py (registers on the real
`server.app`, snapshots + restores state.CONFIG / agent_sessions) kept in its
own file so this file's fixture doesn't grow another concern.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


PASSCODE = 'unlock1234'


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint + runs wire() on import)
    from mc import browser_operate, browser_operate_auth, state
    from mc.blueprints import local_auth as la
    from mc.blueprints import settings_routes as sr

    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    monkeypatch.setattr(browser_operate_auth, '_verifier', None)
    monkeypatch.setattr(browser_operate_auth, '_cookie_secret', '')
    browser_operate.revoke_all()
    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    la._local_auth_set_passcode(PASSCODE)
    la._LOCAL_AUTH_FAILS.clear()

    settings_path = tmp_path / 'settings.json'
    config_path = tmp_path / 'config.json'
    projects_base = tmp_path / 'projects_base'
    projects_base.mkdir()
    monkeypatch.setattr(sr, 'SETTINGS_PATH', settings_path)
    monkeypatch.setattr(sr, 'CONFIG_PATH', config_path)
    monkeypatch.setattr(sr, 'PROJECTS_BASE', projects_base)

    cfg_snapshot = dict(state.CONFIG)
    sess_snapshot = dict(state.agent_sessions)
    state.agent_sessions.clear()

    server.app.config['TESTING'] = True

    class Ctx:
        pass
    c = Ctx()
    c.client = server.app.test_client()
    c.state = state
    yield c

    browser_operate.revoke_all()
    state.CONFIG.clear()
    state.CONFIG.update(cfg_snapshot)
    state.agent_sessions.clear()
    state.agent_sessions.update(sess_snapshot)


def test_unattended_session_cannot_change_settings(ctx):
    ctx.state.agent_sessions['scheduled-1'] = {
        'status': 'running', 'trigger_type': 'schedule', 'project_id': 'p'}
    before = ctx.state.CONFIG.get('agent_permission_mode')
    # Correct passcode supplied too — proves the refusal is the
    # is_unattended_caller() gate firing, not the passcode gate.
    res = ctx.client.put('/api/config', json={'agent_permission_mode': 'bypassPermissions',
                                               'passcode': PASSCODE})
    assert res.status_code == 403
    assert ctx.state.CONFIG.get('agent_permission_mode') == before


def test_unidentifiable_running_session_fails_closed(ctx):
    ctx.state.agent_sessions['unidentifiable-1'] = {
        'status': 'running', 'trigger_type': '', 'project_id': None}
    before = ctx.state.CONFIG.get('scheduler_paused')
    res = ctx.client.put('/api/config', json={'scheduler_paused': True, 'passcode': PASSCODE})
    assert res.status_code == 403
    assert ctx.state.CONFIG.get('scheduler_paused') == before


def test_dashboard_request_succeeds_even_while_an_agent_is_running(ctx):
    # 2026-09-14, UNATTENDED_AGENT_PERMISSIONS_AUDIT §7: a real, live bug —
    # Ron's own dashboard PUT (always carries the browser Origin header) used
    # to get refused by this exact gate whenever ANY agent, anywhere, was
    # running non-manually — not just one touching this project.
    ctx.state.agent_sessions['scheduled-1'] = {
        'status': 'running', 'trigger_type': 'schedule', 'project_id': 'p'}
    res = ctx.client.put('/api/config', json={'agent_permission_mode': 'bypassPermissions',
                                               'passcode': PASSCODE},
                         headers={'Origin': 'http://localhost:5199'})
    assert res.status_code == 200
    assert ctx.state.CONFIG.get('agent_permission_mode') == 'bypassPermissions'


def test_manual_session_and_no_session_still_succeed(ctx):
    res = ctx.client.put('/api/config', json={'agent_name': 'Vector', 'passcode': PASSCODE})
    assert res.status_code == 200
    assert ctx.state.CONFIG['agent_name'] == 'Vector'

    ctx.state.agent_sessions['manual-1'] = {
        'status': 'running', 'trigger_type': 'manual', 'project_id': 'p'}
    res = ctx.client.put('/api/config', json={'log_level': 'warn', 'passcode': PASSCODE})
    assert res.status_code == 200
    assert ctx.state.CONFIG['log_level'] == 'warn'


def test_unattended_browser_operate_needs_human_and_passcode(ctx, monkeypatch):
    from mc import caller_attribution
    key = 'browser_unattended_operate_enabled'
    headers = {'Origin': 'http://localhost:5199'}
    ctx.state.CONFIG.pop(key, None)
    assert ctx.client.get('/api/config').json[key] is False
    assert ctx.client.put('/api/config', json={key: True}, headers=headers).status_code == 403

    ctx.state.agent_sessions['manual-1'] = {'status': 'running', 'trigger_type': 'manual', 'project_id': 'p'}
    monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *args:
                        caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'manual-1'))
    refused = ctx.client.put('/api/config', json={key: True, 'passcode': PASSCODE}, headers=headers)
    assert refused.status_code == 403 and refused.json['error'] == 'human_only'
    assert key not in ctx.state.CONFIG

    monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *args:
                        caller_attribution.Attribution(caller_attribution.UNATTRIBUTED))
    assert ctx.client.put('/api/config', json={key: 'true', 'passcode': PASSCODE}, headers=headers).status_code == 400
    assert ctx.client.put('/api/config', json={key: True, 'passcode': PASSCODE}, headers=headers).status_code == 200
    assert ctx.client.get('/api/config').json[key] is True
    assert ctx.client.get('/api/browser/agent-read').json['unattended_operate_enabled'] is True


def test_operate_ignores_unbound_config_and_pins_the_passcode(ctx, tmp_path, monkeypatch):
    import json
    from mc import browser_agent_read, browser_operate
    from mc.blueprints import local_auth

    key = browser_operate.CONFIG_KEY
    monkeypatch.setattr(browser_agent_read, 'policy_path', lambda: tmp_path / 'browser_agent_read.json')
    ctx.state.CONFIG[key] = True
    (tmp_path / 'config.json').write_text(json.dumps({key: True}))
    browser_agent_read.policy_path().write_text(json.dumps({'saved': {'operate_domains': ['example.org']}}))
    assert ctx.client.get('/api/config').json[key] is False
    assert browser_agent_read.get_operate_domains('saved') == []

    # Use a fixture passcode record different from the one accepted at setup.
    local_auth._local_auth_set_passcode('fixture-replacement', refresh_operate_proof=False)
    response = ctx.client.put('/api/config', json={key: True, 'passcode': 'fixture-replacement'},
                              headers={'Origin': 'http://localhost:5199'})
    assert response.status_code == 403 and response.json['error'] == 'bad_passcode'
    assert ctx.client.get('/api/config').json[key] is False


def test_operate_approvals_reload_and_passcode_change_revokes_disk(ctx, monkeypatch):
    import json
    from mc import browser_agent_read, browser_operate, browser_operate_auth
    from mc.blueprints import browser_routes, local_auth

    key = browser_operate.CONFIG_KEY
    headers = {'Origin': 'http://localhost:5199'}
    monkeypatch.setattr(browser_routes, 'named_profile_exists', lambda name: name == 'saved')
    assert ctx.client.put('/api/browser/profiles/saved/agent-read', headers=headers,
                          json={'enabled': True, 'domains': ['example.org'], 'passcode': PASSCODE}).status_code == 200
    assert ctx.client.put('/api/config', headers=headers, json={key: True, 'passcode': PASSCODE}).status_code == 200
    before = browser_operate.grant('saved')
    assert before is not None and before.current()
    auth = local_auth._load_local_auth()
    browser_operate_auth.remember(auth, startup=True)
    restored = browser_operate.grant('saved')
    assert restored is not None and restored.domains == ('example.org',) and restored.current()
    assert not before.current()

    assert ctx.client.put('/api/config', headers=headers, json={key: False}).status_code == 200
    browser_operate_auth.remember(auth, startup=True)
    assert not browser_operate.enabled() and browser_operate.grant('saved') is not None
    assert ctx.client.put('/api/config', headers=headers, json={key: True, 'passcode': PASSCODE}).status_code == 200

    assert ctx.client.post('/api/local-auth/set', headers=headers,
                           json={'current': PASSCODE, 'passcode': 'fixture-new-pass'}).status_code == 200
    saved = json.loads(browser_agent_read.policy_path().read_text(encoding='utf-8'))
    assert saved[key] is False and saved['profiles'] == {}
    browser_operate_auth.remember(local_auth._load_local_auth(), startup=True)
    assert not browser_operate.enabled() and not browser_operate.profiles()
    assert not browser_agent_read.get_policy('saved')['enabled']


def test_authenticated_lan_can_reduce_operate_when_dashboard_verifier_is_damaged(ctx):
    from mc import browser_operate
    from mc.blueprints import local_auth

    cookie = local_auth._local_auth_make_cookie()
    ctx.client.set_cookie(local_auth._LOCAL_AUTH_COOKIE, cookie, domain='192.168.1.10')
    lan = {'REMOTE_ADDR': '192.168.1.27'}
    # A phone's browser sends the address it opened as both Host and Origin.
    headers = {'Host': '192.168.1.10:5199', 'Origin': 'http://192.168.1.10:5199'}
    key = browser_operate.CONFIG_KEY
    browser_operate.set_enabled(True)
    browser_operate.set_domains('saved', ['example.org'])
    local_auth.LOCAL_AUTH_PATH.write_text('{')
    assert ctx.client.put('/api/config', json={key: False, 'agent_name': 'changed'},
                          headers=headers, environ_overrides=lan).status_code == 401
    assert ctx.client.put('/api/config', json={key: False},
                          headers=headers, environ_overrides=lan).status_code == 200
    grant_path = '/api/browser/profiles/saved/agent-operate'
    assert ctx.client.put(grant_path, json={'domains': []},
                          headers=headers, environ_overrides=lan).status_code == 200
    assert not browser_operate.enabled() and not browser_operate.profiles()
    ctx.client.delete_cookie(local_auth._LOCAL_AUTH_COOKIE, domain='192.168.1.10')
    assert ctx.client.put('/api/config', json={key: False},
                          headers=headers, environ_overrides=lan).status_code == 401


def test_failed_operate_save_keeps_other_committed_config_in_sync(ctx, monkeypatch):
    import json
    from mc import browser_agent_read, browser_operate
    from mc.blueprints import settings_routes

    def fail_save(*args, **kwargs):
        raise OSError('fixture policy write refused')

    monkeypatch.setattr(browser_agent_read, 'write_json_atomic', fail_save)
    response = ctx.client.put('/api/config', headers={'Origin': 'http://localhost:5199'}, json={
        browser_operate.CONFIG_KEY: True, 'agent_name': 'Fixture', 'passcode': PASSCODE,
    })
    assert response.status_code == 500 and response.json['updated'] == ['agent_name']
    assert not browser_operate.enabled()
    assert json.loads(settings_routes.CONFIG_PATH.read_text(encoding='utf-8'))['agent_name'] == 'Fixture'
    assert ctx.state.CONFIG['agent_name'] == 'Fixture'
