import json

import pytest
from flask import Flask

from mc import state
from mc.blueprints import project_open_timing_routes as timing


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(state, 'CONFIG', {})
    app = Flask(__name__)
    app.register_blueprint(timing.create_blueprint(tmp_path / 'data'))
    return app.test_client()


def sample(device='a' * 32, opened=1_800_000_000_000):
    return {
        'device_id': device, 'project_id': 'mission_control',
        'opened_at_ms': opened, 'viewport_width': 412, 'apk_version': '2.12.3',
        'body_ms': 26, 'chat_list_ms': 450, 'first_chat_row_ms': 480,
        'window_ms': 30_000, 'resources_omitted': 0,
        'resources': [['/api/project/:project/conversations', 8, 240, 440, 9152, 'h2']],
    }


def test_write_read_and_retention_are_per_device(client, monkeypatch, tmp_path):
    labels = {'remote-session': {'label': 'Phone', 'ua': 'must never be copied'}}
    monkeypatch.setattr(timing.remote_routes, '_is_cf_tunneled_request', lambda: True)
    monkeypatch.setattr(timing.remote_routes, '_cf_session_nonce_from_request', lambda: 'remote-session')
    monkeypatch.setattr(timing.remote_routes, '_load_session_labels', lambda: labels)
    endpoint = timing.ENDPOINT
    assert client.get(endpoint).json == {'enabled': True, 'records': []}
    for index in range(52):
        assert client.post(endpoint, json=sample(opened=index)).status_code == 201
    monkeypatch.setattr(timing.remote_routes, '_is_cf_tunneled_request', lambda: False)
    assert client.post(endpoint, json=sample('b' * 32)).status_code == 201
    result = client.get(endpoint, query_string={'device_label': 'Phone', 'limit': 51})
    assert result.headers['Cache-Control'] == 'no-store'
    records = result.json['records']
    assert [row['opened_at_ms'] for row in records] == list(range(51, 1, -1))
    assert records[0] == dict(sample(opened=51), id=52, device_label='Phone')
    desktop = client.get(endpoint, query_string={'device_id': 'b' * 32}).json['records']
    assert len(desktop) == 1 and desktop[0]['device_label'] is None
    assert (tmp_path / 'data' / 'diag' / 'project_open_timing.sqlite3').is_file()
    assert not (tmp_path / 'data' / 'projects').exists()

    # Re-registering in a fresh app simulates a restart with the same data root.
    restarted = Flask('restarted')
    restarted.register_blueprint(timing.create_blueprint(tmp_path / 'data'))
    assert restarted.test_client().get(endpoint + '?limit=1').json['records'] == desktop


def test_disabled_and_invalid_submissions(client, monkeypatch):
    endpoint = timing.ENDPOINT
    bad_route = ['/api/project/private-id/conversations?query=private', 8, 240, 440, 9152, 'h2']
    assert client.post(endpoint, json=dict(sample(), resources=[bad_route])).status_code == 400
    assert client.post(endpoint, json=dict(sample(), device_label='provided by client')).status_code == 400
    assert client.post(endpoint, json=dict(sample(), body_ms=30_001)).status_code == 400
    assert client.post(endpoint, json=dict(sample(), viewport_width=True)).status_code == 400
    assert client.post(endpoint, data=json.dumps(sample())).status_code == 415
    assert client.post(endpoint, json={'oversized': 'x' * timing.MAX_BODY}).status_code == 413
    assert client.get(endpoint + '?limit=0').status_code == 400
    assert client.get(endpoint + '?device_id=invalid').status_code == 400
    assert client.post(endpoint, json=sample()).status_code == 201

    monkeypatch.setitem(state.CONFIG, timing.CONFIG_KEY, False)
    assert client.post(endpoint, json=sample()).status_code == 204
    data = client.get(endpoint).json
    assert data['enabled'] is False
    assert len(data['records']) == 1


@pytest.mark.parametrize('view', [
    {'chat_view_ms': None, 'list_mode': 'chats'},     # the list never came
    {'chat_view_ms': 700, 'list_mode': None},         # opened straight into a chat
    {'chat_view_ms': None, 'list_mode': 'topics'},    # a list with no conversation rows
])
def test_both_probe_shapes_are_accepted(client, view):
    record = dict(sample(), first_chat_row_ms=None, **view)
    assert client.post(timing.ENDPOINT, json=record).status_code == 201
    assert client.post(timing.ENDPOINT, json=sample()).status_code == 201  # an older tab
    old, new = client.get(timing.ENDPOINT).json['records']
    assert {k: new[k] for k in view} == view
    assert not set(view) & set(old)


@pytest.mark.parametrize('extra', [
    {'chat_view_ms': 700},
    {'chat_view_ms': 30_001, 'list_mode': None},
    {'chat_view_ms': None, 'list_mode': 'private title'},
])
def test_a_malformed_view_is_refused(client, extra):
    assert client.post(timing.ENDPOINT, json=dict(sample(), **extra)).status_code == 400
