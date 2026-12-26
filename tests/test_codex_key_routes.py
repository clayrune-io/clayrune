"""Status and settings routes for Codex on an API key
(docs/CODEX_KEY_BILLING_SPEC.md sections 3, 7 and 9). Fakes only.

The passcode check itself is shared with the vault routes and tested there. Here
a stand-in answers for it, so these tests prove WHEN the routes ask for it and
that a refusal changes nothing."""
import json
from datetime import timedelta

import pytest
from flask import Flask, jsonify

from codex_key_fakes import SECRET, world  # noqa: F401
from mc import codex_key_budget as budget

PASSCODE = 'typed-by-a-person'
ORIGIN = {'Origin': 'http://localhost'}
ON = {'enabled': True, 'secret_name': 'openai-codex'}


@pytest.fixture
def client(world, monkeypatch):
    from mc.blueprints import codex_key_routes
    from mc.state import agent_sessions

    def check(data):
        return None if data.get('passcode') == PASSCODE else (jsonify({'error': 'bad_passcode'}), 403)
    monkeypatch.setattr(codex_key_routes, '_require_human_passcode', check)
    saved = dict(agent_sessions)
    agent_sessions.clear()
    app = Flask(__name__)
    app.register_blueprint(codex_key_routes.bp)
    yield app.test_client()
    agent_sessions.clear()
    agent_sessions.update(saved)


def put(client, passcode=None, **change):
    body = {**change, **({'passcode': passcode} if passcode is not None else {})}
    return client.put('/api/codex-key/settings', json=body)


def stored():
    p = budget.settings_path()
    return p.read_bytes() if p.exists() else None


def test_the_routes_use_the_vaults_own_passcode_check():
    from mc.blueprints import codex_key_routes, secrets_routes
    assert codex_key_routes._require_human_passcode is secrets_routes._require_human_passcode


def test_a_fresh_install_is_off(client):
    got = client.get('/api/codex-key/status').get_json()
    assert got['state'] == 'off' and got['applies'] is True
    assert got['settings']['enabled'] is False and got['settings']['cap_usd'] == 25


@pytest.mark.parametrize('change', [
    {'enabled': True}, {'cap_usd': 30}, {'secret_name': 'other'}, {'max_runs': 3},
    {'prices': {'gpt-9': {'input': 1, 'cached': 1, 'write': 1, 'output': 1}}}])
def test_every_change_that_can_spend_more_needs_the_right_passcode(client, change):
    for wrong in (None, 'a-guess'):
        assert put(client, wrong, **change).status_code == 403
        assert stored() is None
    assert put(client, PASSCODE, **change).status_code == 200
    assert stored() is not None


def test_a_browser_origin_is_not_a_passcode(client):
    r = client.put('/api/codex-key/settings', json=ON, headers=ORIGIN)
    assert r.status_code == 403 and stored() is None


def test_lowering_the_cap_and_turning_off_need_none(client):
    assert put(client, PASSCODE, **ON).status_code == 200
    assert put(client, cap_usd=5).get_json()['settings']['cap_usd'] == 5
    assert put(client, enabled=False).get_json()['state'] == 'off'


def test_an_unattended_agent_reads_the_status_and_changes_nothing(client):
    from mc.state import agent_sessions
    assert put(client, PASSCODE, **ON).status_code == 200
    before = stored()
    agent_sessions['cron-1'] = {'status': 'running', 'trigger_type': 'schedule', 'project_id': 'p'}
    assert client.get('/api/codex-key/status').status_code == 200
    for passcode in (None, PASSCODE):
        assert put(client, passcode, enabled=False).status_code == 403
        assert put(client, passcode, cap_usd=1).status_code == 403
        assert client.post('/api/codex-key/retry', json={'passcode': passcode}).status_code == 403
        assert client.post('/api/codex-key/restart-count',
                           json={'passcode': passcode}).status_code == 403
    assert stored() == before


@pytest.mark.parametrize('body', [[], 'x', {'cap_usd': -1}, {'cap_usd': 'NaN'}, {'enabled': 1},
                                  {'spent_usd': 0}, {'resets_at': '2030-01-01T00:00:00Z'},
                                  {'window': None}, {'tier': 'priority'}])
def test_a_bad_field_or_one_that_could_move_the_window_is_refused(client, body):
    if isinstance(body, dict):
        body = {**body, 'passcode': PASSCODE}
    assert client.put('/api/codex-key/settings', json=body).status_code == 400
    assert stored() is None


def test_try_again_needs_the_passcode_and_clears_the_halt(client):
    put(client, PASSCODE, **ON)
    budget.halt('key_rejected', secret_name='openai-codex', secret_version='v1')
    assert client.get('/api/codex-key/status').get_json()['state'] == 'halted'
    assert client.post('/api/codex-key/retry', json={}).status_code == 403
    assert client.get('/api/codex-key/status').get_json()['halt']['kind'] == 'key_rejected'
    r = client.post('/api/codex-key/retry', json={'passcode': PASSCODE})
    assert r.get_json()['state'] == 'ready'


def test_turning_off_and_on_again_does_not_refill_the_cap(client, world):
    put(client, PASSCODE, **ON)
    world.spend(7.0)
    put(client, enabled=False)
    got = put(client, PASSCODE, enabled=True).get_json()
    assert got['window']['spent_usd'] == 7.0


def test_a_damaged_spend_record_is_reported_and_never_replaced(client):
    put(client, PASSCODE, **ON)
    budget.ledger_path().write_bytes(b'\0' * 100)
    assert client.get('/api/codex-key/status').get_json()['state'] == 'unreadable'
    put(client, PASSCODE, cap_usd=50)
    assert client.post('/api/codex-key/retry', json={'passcode': PASSCODE}).status_code == 409
    assert budget.ledger_path().read_bytes() == b'\0' * 100


@pytest.mark.parametrize('damaged', [True, False], ids=['damaged', 'missing'])
def test_restarting_the_count_is_its_own_action_with_a_passcode(client, world, damaged):
    put(client, PASSCODE, **ON)
    world.spend(7.0)
    if damaged:
        budget.ledger_path().write_bytes(b'\0' * 100)
    else:
        budget.ledger_path().unlink()
    restart = lambda **body: client.post('/api/codex-key/restart-count', json=body)
    assert client.get('/api/codex-key/status').get_json()['can_restart_count'] is True
    for body in ({}, {'passcode': 'a-guess'}):
        assert restart(**body).status_code == 403
        assert client.get('/api/codex-key/status').get_json()['state'] == 'unreadable'
    r = restart(passcode=PASSCODE)
    got = r.get_json()
    assert r.status_code == 200 and got['state'] == 'ready'
    assert got['can_restart_count'] is False and got['window'] is None
    assert 'no longer counted' in got['message']
    if damaged:
        assert (world.data / got['kept_file']).read_bytes() == b'\0' * 100
        assert got['kept_file'] in got['message']
    else:
        assert got['kept_file'] == ''
    world.spend(1.0)
    again = restart(passcode=PASSCODE)
    assert again.status_code == 409 and 'nothing to repair' in again.get_json()['error']
    assert world.spent() == 1.0


def test_no_answer_carries_a_key_and_the_figures_say_whose_count_they_are(client, world):
    got = put(client, PASSCODE, **ON).get_json()
    text = json.dumps(got)
    assert SECRET not in text and PASSCODE not in text
    assert 'not OpenAI' in got['cost_basis']
    assert got['worst_case_overshoot_usd']['gpt-6.2-sol'] > 0
    assert world.opened == 0


def test_a_chats_cost_is_answered_while_it_runs_and_after(client, world):
    put(client, PASSCODE, **ON)
    held = budget.reserve(session_id='s1', model='gpt-6.2-sol', baseline={},
                          resets_at=(budget.now() + timedelta(days=3)).isoformat(),
                          secret_version='v1')
    get = lambda: client.get('/api/codex-key/status?session_id=s1').get_json()
    assert get()['session'] == {'session_id': 's1', 'cost_usd': 0.0, 'running': True}
    budget.settle(held.run_id, 0.25, how='counted')
    got = get()
    assert got['session'] == {'session_id': 's1', 'cost_usd': 0.25, 'running': False}
    assert [(r['session_id'], r['usd']) for r in got['recent']] == [('s1', 0.25)]
    assert 'session' not in client.get('/api/codex-key/status').get_json()
    budget.ledger_path().write_bytes(b'\0' * 100)
    assert get()['session']['cost_usd'] is None      # unknown is not "nothing spent"


def test_the_server_registers_the_routes():
    import server
    rules = {r.rule for r in server.app.url_map.iter_rules()}
    assert {'/api/codex-key/status', '/api/codex-key/settings', '/api/codex-key/retry',
            '/api/codex-key/restart-count'} <= rules
