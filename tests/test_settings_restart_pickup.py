"""The restart pickup switch uses the regular Settings write gates."""
import json

import pytest
from flask import Flask

from mc import state
from mc.blueprints import local_auth, settings_routes


KEY = 'agent_survive_restart_enabled'
PASSCODE = 'synthetic-test-passcode'
DASHBOARD = {'Origin': 'http://localhost:5199'}


@pytest.fixture
def config_client(tmp_path, monkeypatch):
    config_path = tmp_path / 'config.json'
    monkeypatch.setattr(settings_routes, 'CONFIG_PATH', config_path)
    monkeypatch.setattr(state, 'CONFIG', {'sticky_agent_settings': True})
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    local_auth._local_auth_set_passcode(PASSCODE, refresh_operate_proof=False)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(settings_routes.bp)
    return app.test_client(), config_path


def test_missing_key_reads_as_off(config_client):
    client, config_path = config_client
    assert client.get('/api/config').json[KEY] is False
    assert KEY not in state.CONFIG
    assert not config_path.exists()


def test_passcode_saves_both_values_without_flagging_live_agents(config_client, monkeypatch):
    client, config_path = config_client
    session = {'mode': 'B', 'provider': 'claude', 'process_alive': True}
    monkeypatch.setitem(state.agent_sessions, 'restart-pickup-test-chat', session)

    for value in (True, False):
        response = client.put('/api/config', json={KEY: value, 'passcode': PASSCODE},
                              headers=DASHBOARD)
        assert response.status_code == 200
        assert response.json['updated'] == [KEY]
        assert response.json['respawn_flagged'] == 0
        assert '_needs_respawn' not in session
        assert json.loads(config_path.read_text(encoding='utf-8'))[KEY] is value
        assert state.CONFIG[KEY] is value
        assert client.get('/api/config').json[KEY] is value


def test_missing_passcode_is_refused(config_client):
    client, config_path = config_client
    response = client.put('/api/config', json={KEY: True}, headers=DASHBOARD)
    assert response.status_code == 403
    assert response.json['error'] == 'bad_passcode'
    assert KEY not in state.CONFIG
    assert not config_path.exists()


def test_unattended_caller_is_refused_with_correct_passcode(config_client, monkeypatch):
    client, config_path = config_client
    monkeypatch.setitem(state.agent_sessions, 'restart-pickup-test-schedule',
                        {'status': 'running', 'trigger_type': 'schedule'})
    response = client.put('/api/config', json={KEY: True, 'passcode': PASSCODE})
    assert response.status_code == 403
    assert 'unattended' in response.json['error']
    assert KEY not in state.CONFIG
    assert not config_path.exists()


@pytest.mark.parametrize('value', ['false', 0, 1, None, [], {}])
def test_non_boolean_rejects_entire_write(config_client, value):
    client, config_path = config_client
    before = dict(state.CONFIG)
    config_path.write_text(json.dumps(before), encoding='utf-8')
    contents = config_path.read_bytes()

    response = client.put('/api/config',
                          json={KEY: value, 'sticky_agent_settings': False, 'passcode': PASSCODE},
                          headers=DASHBOARD)
    assert response.status_code == 400
    assert response.json['error'] == f'{KEY} must be true or false'
    assert state.CONFIG == before
    assert config_path.read_bytes() == contents
