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
    from mc import state
    from mc.blueprints import local_auth as la
    from mc.blueprints import settings_routes as sr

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


def test_operate_ignores_disk_authority_and_pins_the_passcode(ctx, tmp_path, monkeypatch):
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


def test_authenticated_lan_can_reduce_operate_when_dashboard_verifier_is_damaged(ctx):
    from mc import browser_operate
    from mc.blueprints import local_auth

    cookie = local_auth._local_auth_make_cookie()
    ctx.client.set_cookie(local_auth._LOCAL_AUTH_COOKIE, cookie)
    lan = {'REMOTE_ADDR': '192.168.1.27'}
    headers = {'Origin': 'http://192.168.1.10:5199'}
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
    ctx.client.delete_cookie(local_auth._LOCAL_AUTH_COOKIE)
    assert ctx.client.put('/api/config', json={key: False},
                          headers=headers, environ_overrides=lan).status_code == 401
