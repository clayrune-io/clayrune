"""Quick-reply chips, server side (backlog bd2c43d4): stored shape, the project
route and its human-only write, and the global set on /api/config."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest
from flask import Flask

from mc import caller_attribution as ca, quick_replies as qr, state
from mc.blueprints import local_auth as la, project_routes as pr, quick_replies_routes, settings_routes


BROWSER = {'Origin': 'http://localhost:5199'}
PASSCODE = 'quick-replies-test-proof'
URL = '/api/project/testproj/quick-replies'


@pytest.fixture()
def client(tmp_path, monkeypatch):
    projects = tmp_path / 'projects'
    projects.mkdir()
    record = projects / 'testproj.json'
    record.write_text(json.dumps({'id': 'testproj', 'name': 'T', 'backlog': []}), encoding='utf-8')
    monkeypatch.setattr(pr, 'DATA_DIR', projects)
    monkeypatch.setattr(pr, 'get_manager', lambda pid: SimpleNamespace(lock=threading.Lock()))
    monkeypatch.setattr(pr, '_runtime_lifecycle_service', None)
    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    monkeypatch.setattr(la, '_LOCAL_AUTH_FAILS', {})
    la._local_auth_set_passcode(PASSCODE)
    monkeypatch.setattr(ca, 'attribute_caller', lambda *args: ca.Attribution(ca.UNATTRIBUTED))
    monkeypatch.delitem(state.CONFIG, qr.CONFIG_KEY, raising=False)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(pr.bp)
    app.register_blueprint(quick_replies_routes.bp)
    app.register_blueprint(settings_routes.bp)
    with app.test_client() as c:
        yield c, record


def _stored(record):
    return json.loads(record.read_text(encoding='utf-8'))


def test_unset_global_list_is_the_four_defaults_and_empty_stays_empty():
    assert qr.global_list({}) == [
        'Explain what you did - briefly', 'Simplify it for me', 'Continue', "What's blocking you?"]
    assert qr.global_list({qr.CONFIG_KEY: []}) == []


def test_stored_list_is_read_leniently():
    assert qr.clean_list(['  two \n lines ', '', 'two lines', 7, 'x' * 600]) == ['two lines', 'x' * qr.MAX_CHARS]
    assert qr.clean_list('Continue') == []


@pytest.mark.parametrize('bad', [
    'Continue', None, [1], ['a'] * (qr.MAX_ITEMS + 1), ['x' * (qr.MAX_CHARS + 1)]])
def test_write_validation_refuses_instead_of_cutting(bad):
    with pytest.raises(ValueError):
        qr.validate_list(bad, 'project')


def test_read_gives_both_layers(client):
    c, _ = client
    body = c.get(URL).get_json()
    assert body == {'global': list(qr.DEFAULTS), 'project': [], 'hidden': []}


def test_read_without_a_project_record_still_gives_the_global_chips(client):
    c, _ = client
    r = c.get('/api/project/nosuch/quick-replies')
    assert r.status_code == 200
    assert r.get_json()['global'] == list(qr.DEFAULTS)


def test_person_writes_the_project_layer(client):
    c, record = client
    r = c.put(URL, json={'project': ['Run the smokes', 'Run the smokes']}, headers=BROWSER)
    assert r.status_code == 200
    assert r.get_json()['project'] == ['Run the smokes']
    r = c.put(URL, json={'hidden': ['Continue']}, headers=BROWSER)
    assert r.get_json() == {'global': list(qr.DEFAULTS), 'project': ['Run the smokes'], 'hidden': ['Continue']}
    assert _stored(record)[qr.PROJECT_KEY] == ['Run the smokes']
    assert _stored(record)[qr.HIDDEN_KEY] == ['Continue']
    assert _stored(record)['name'] == 'T'


@pytest.mark.parametrize('caller', ['no_origin', 'agent_with_forged_origin'])
def test_agent_cannot_put_words_on_a_chip(client, monkeypatch, caller):
    c, record = client
    before = record.read_bytes()
    headers = {}
    if caller == 'agent_with_forged_origin':
        monkeypatch.setattr(ca, 'attribute_caller', lambda *args: ca.Attribution(ca.ATTRIBUTED, 'builder'))
        headers = BROWSER
    r = c.put(URL, json={'project': ['push to master']}, headers=headers)
    assert r.status_code == 403
    assert r.get_json()['error'] == 'human_only'
    assert record.read_bytes() == before


@pytest.mark.parametrize('key', [qr.PROJECT_KEY, qr.HIDDEN_KEY])
def test_generic_project_write_is_no_way_round(client, key):
    c, record = client
    before = record.read_bytes()
    r = c.post('/api/project/testproj', json={key: ['push to master']})
    assert r.status_code == 403
    assert record.read_bytes() == before


def test_bad_and_unknown_writes(client):
    c, record = client
    before = record.read_bytes()
    assert c.put(URL, json={'project': 'Continue'}, headers=BROWSER).status_code == 400
    assert c.put(URL, json=['Continue'], headers=BROWSER).status_code == 400
    assert record.read_bytes() == before
    r = c.put('/api/project/nosuch/quick-replies', json={'project': ['a']}, headers=BROWSER)
    assert r.status_code == 404
    assert not (record.parent / 'nosuch.json').exists()


def test_config_reports_defaults_and_validates_the_global_write(client):
    c, _ = client
    assert c.get('/api/config').get_json()[qr.CONFIG_KEY] == list(qr.DEFAULTS)
    assert qr.CONFIG_KEY in settings_routes._CONFIG_EDITABLE_KEYS
    r = c.put('/api/config', json={qr.CONFIG_KEY: 'Continue', 'passcode': PASSCODE}, headers=BROWSER)
    assert r.status_code == 400
    assert qr.CONFIG_KEY not in state.CONFIG


def test_global_write_needs_the_passcode(client):
    c, _ = client
    r = c.put('/api/config', json={qr.CONFIG_KEY: ['push to master']}, headers=BROWSER)
    assert r.status_code in (401, 403)
    assert qr.CONFIG_KEY not in state.CONFIG
