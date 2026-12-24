"""MC-1105: "How you sign in" can be changed on a social account that is already saved.

Temp Desk store and temp passcode. No browser, vendor or vault value is touched.
"""
import copy
import json

import pytest
from flask import Flask

from mc import desk
from mc.blueprints import desk_signin_method_routes as routes
from mc.blueprints import local_auth

PASSCODE = 'test-passcode-1105'


def _store():
    data = desk._empty_store()
    data['accounts'] = {
        'acc-tiktok': {'id': 'acc-tiktok', 'platform': 'tiktok', 'identity': 'person', 'label': 'Person',
                       'browser_profile': 'main', 'signin_method': 'phone_code', 'read_via': 'pane',
                       'permission_policy': {'keep': True},
                       'browser_setup': {'account_kind': 'account', 'service': 'tiktok', 'route_id': 'browser',
                                         'refs': {'browser_profile': 'main', 'login': 'saved-login'},
                                         'signin_method': 'phone_code', 'saved_at': 'then'}},
        'acc-legacy': {'id': 'acc-legacy', 'platform': 'x', 'identity': 'old'},
        'acc-blog': {'id': 'acc-blog', 'platform': 'blog', 'identity': 'site'},
    }
    data['services'] = {
        'svc-same': {'id': 'svc-same', 'account_id': 'acc-tiktok',
                     'browser_connection': {'browser_profile': 'main', 'signin_method': 'phone_code'}},
        'svc-other': {'id': 'svc-other', 'account_id': 'acc-tiktok',
                      'browser_connection': {'browser_profile': 'second', 'signin_method': 'other'}},
    }
    return data


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)
    monkeypatch.setattr(desk, 'STORE_PATH', tmp_path / 'desk.json')
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    local_auth._LOCAL_AUTH_FAILS.clear()
    local_auth._local_auth_set_passcode(PASSCODE)
    desk._write_store(_store())
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


def url(account_id='acc-tiktok'):
    return f'/api/desk/connect/signin-method/{account_id}'


def opened(client, account_id='acc-tiktok'):
    r = client.get(url(account_id))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def save(client, revision, method='google', account_id='acc-tiktok', passcode=PASSCODE, **extra):
    return client.post(url(account_id),
                       json={'signin_method': method, 'revision': revision, 'passcode': passcode, **extra})


def records():
    return desk._read_store()


def test_open_reads_the_saved_method_without_writing(client):
    before = desk.STORE_PATH.read_bytes()
    assert opened(client)['signin_method'] == 'phone_code'
    assert opened(client, 'acc-legacy')['signin_method'] == 'other'
    assert desk.STORE_PATH.read_bytes() == before


def test_save_changes_the_method_and_nothing_else(client):
    before = copy.deepcopy(records())
    r = save(client, opened(client)['revision'])
    assert r.status_code == 200, r.get_json()
    after = records()
    expected = copy.deepcopy(before)
    expected['accounts']['acc-tiktok']['signin_method'] = 'google'
    expected['accounts']['acc-tiktok']['browser_setup']['signin_method'] = 'google'
    expected['services']['svc-same']['browser_connection']['signin_method'] = 'google'
    assert after == expected
    assert opened(client)['signin_method'] == 'google'


def test_a_legacy_account_gets_its_first_method(client):
    r = save(client, opened(client, 'acc-legacy')['revision'], account_id='acc-legacy')
    assert r.status_code == 200
    assert records()['accounts']['acc-legacy'] == {'id': 'acc-legacy', 'platform': 'x', 'identity': 'old',
                                                   'signin_method': 'google'}


def test_nothing_secret_sent_with_the_save_is_stored(client):
    r = save(client, opened(client)['revision'], password='SENTINEL-PW', code='SENTINEL-CODE',
             cookie='SENTINEL-COOKIE')
    assert r.status_code == 200
    stored = desk.STORE_PATH.read_text(encoding='utf-8')
    assert 'SENTINEL' not in stored and PASSCODE not in stored
    assert 'saved-login' not in json.dumps(r.get_json())


def test_wrong_passcode_changes_nothing(client):
    revision = opened(client)['revision']
    before = desk.STORE_PATH.read_bytes()
    assert save(client, revision, passcode='nope').status_code == 403
    assert desk.STORE_PATH.read_bytes() == before


def test_an_unattended_caller_is_refused_even_with_the_passcode(client, monkeypatch):
    revision = opened(client)['revision']
    monkeypatch.setattr(routes, 'is_unattended_caller', lambda: True)
    before = desk.STORE_PATH.read_bytes()
    r = save(client, revision)
    assert r.status_code == 403 and r.get_json()['code'] == 'human_required'
    assert desk.STORE_PATH.read_bytes() == before


def test_the_second_of_two_open_edits_is_refused(client):
    first, second = opened(client)['revision'], opened(client)['revision']
    assert save(client, first, 'google').status_code == 200
    r = save(client, second, 'browser_password')
    assert r.status_code == 409 and r.get_json()['code'] == 'account_changed'
    assert records()['accounts']['acc-tiktok']['signin_method'] == 'google'


@pytest.mark.parametrize('field,value', [('identity', 'someone-else'), ('browser_profile', 'second')])
def test_an_account_changed_since_edit_opened_is_refused(client, field, value):
    revision = opened(client)['revision']
    data = records()
    data['accounts']['acc-tiktok'][field] = value
    desk._write_store(data)
    r = save(client, revision)
    assert r.status_code == 409 and r.get_json()['code'] == 'account_changed'
    assert records() == data


def test_a_change_made_while_the_passcode_is_checked_is_refused(client, monkeypatch):
    revision = opened(client)['revision']

    def change_then_allow(_data):
        data = records()
        data['accounts']['acc-tiktok']['signin_method'] = 'other'
        data['accounts']['acc-tiktok']['browser_setup']['signin_method'] = 'other'
        desk._write_store(data)
        return None
    monkeypatch.setattr(routes, '_require_human_passcode', change_then_allow)
    assert save(client, revision).status_code == 409
    assert records()['accounts']['acc-tiktok']['signin_method'] == 'other'


def test_a_permission_write_from_the_same_save_does_not_refuse(client):
    revision = opened(client)['revision']
    data = records()
    data['accounts']['acc-tiktok']['permission_policy'] = {'read': True}
    desk._write_store(data)
    assert save(client, revision).status_code == 200
    assert records()['accounts']['acc-tiktok']['permission_policy'] == {'read': True}


@pytest.mark.parametrize('method', ['', None, 'carrier-pigeon', 7])
def test_an_unknown_method_is_refused(client, method):
    r = save(client, opened(client)['revision'], method)
    assert r.status_code == 400
    assert records()['accounts']['acc-tiktok']['signin_method'] == 'phone_code'


def test_blog_and_unknown_accounts_are_refused(client):
    assert client.get(url('acc-blog')).status_code == 400
    assert client.get(url('acc-gone')).status_code == 404
    assert save(client, 'x', account_id='acc-gone').status_code == 404
