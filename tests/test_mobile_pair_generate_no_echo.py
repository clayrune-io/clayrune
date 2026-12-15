"""Exercise both pairing protocols and keep control-plane failures free of secrets."""
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ORIGIN = {'Origin': 'http://localhost:5199'}
PAIR_TOKEN = 'one-time-pair-token+ /%='
REFRESH_URL = 'https://api.clayrune.io/v1/session/refresh'


@pytest.fixture()
def client():
    import server
    server.app.config['TESTING'] = True
    return server.app.test_client()


def _stub_backend(monkeypatch, cp_body):
    from mc.blueprints import push_mobile
    from mc_remote import enrollment
    monkeypatch.setattr(push_mobile, '_get_remote_provider', lambda: object())
    monkeypatch.setattr(push_mobile, '_mobile_pair_load_keystore_identity',
                        lambda: ('dev_test', {}, None))
    calls = []

    def fake_create(**kw):
        calls.append(kw)
        return cp_body
    monkeypatch.setattr(enrollment, 'create_mobile_token_via_cp', fake_create)
    return calls


@pytest.mark.parametrize('refresh_fields', [{}, {'refresh_url': 'https://other.invalid/v1/session/refresh'}])
def test_incomplete_control_plane_response_is_not_echoed(client, monkeypatch, refresh_fields):
    calls = _stub_backend(monkeypatch, {
        'ok': True, 'token_id': 'mt_1', 'label': 'Phone', 'hostname': 'probe.invalid',
        'pair_token': PAIR_TOKEN, **refresh_fields,
    })
    r = client.post('/api/mobile-pair/generate', json={'label': 'Phone'}, headers=ORIGIN)
    assert len(calls) == 1
    assert r.status_code == 502
    body = r.get_json()
    assert body['error'] == 'cp_incomplete_response'
    assert body['message']
    assert 'cp_body' not in body
    assert 'pair_token' in body['cp_fields']  # names only, for diagnosis
    assert PAIR_TOKEN not in r.get_data(as_text=True)


def test_control_plane_error_does_not_echo_credentials(client, monkeypatch):
    _stub_backend(monkeypatch, {'error': PAIR_TOKEN, 'raw': PAIR_TOKEN, 'status': 503})
    r = client.post('/api/mobile-pair/generate', headers=ORIGIN)
    assert r.status_code == 503
    assert r.get_json()['error'] == 'cp_pairing_failed'
    assert PAIR_TOKEN not in r.get_data(as_text=True)


def test_session_pair_token_only_appears_in_the_link(client, monkeypatch):
    _stub_backend(monkeypatch, {
        'ok': True, 'token_id': 'mt_1', 'hostname': 'probe.clayrune.io',
        'pair_token': PAIR_TOKEN, 'refresh_url': REFRESH_URL,
    })
    r = client.post('/api/mobile-pair/generate', json={'label': 'Phone'}, headers=ORIGIN)
    assert r.status_code == 200
    assert r.headers['Cache-Control'] == 'no-store'
    body = r.get_json()
    link = urlsplit(body.pop('pair_uri'))
    assert (link.scheme, link.netloc) == ('clayrune', 'pair')
    assert parse_qs(link.query) == {
        'v': ['2'], 'u': ['https://probe.clayrune.io'], 't': [PAIR_TOKEN], 'r': [REFRESH_URL],
    }
    assert body['token_id'] == 'mt_1'
    assert 'pair_token' not in body
    assert PAIR_TOKEN not in str(body)


def test_legacy_control_plane_returns_v1(client, monkeypatch):
    _stub_backend(monkeypatch, {
        'ok': True, 'token_id': 'mt_2', 'label': 'Phone', 'hostname': 'probe.invalid',
        'client_id': 'cid', 'client_secret': 'csecret',
    })
    r = client.post('/api/mobile-pair/generate', json={'label': 'Phone'}, headers=ORIGIN)
    assert r.status_code == 200
    body = r.get_json()
    assert body['ok'] is True
    assert parse_qs(urlsplit(body['pair_uri']).query) == {
        'v': ['1'], 'u': ['https://probe.invalid'], 'i': ['cid'], 's': ['csecret'],
    }
    assert body['client_id'] == 'cid'


def test_manual_pairing_still_verifies_and_returns_v1(client, monkeypatch):
    from mc.blueprints import push_mobile
    saved = {}
    verified = []

    def verify(*creds):
        verified.append(creds)
        return True, ''

    monkeypatch.setattr(push_mobile, '_mobile_pair_verify', verify)
    monkeypatch.setattr(push_mobile, '_save_mobile_pairing', saved.update)
    monkeypatch.setattr(push_mobile, '_load_mobile_pairing', lambda: saved)
    r = client.put('/api/mobile-pair/config', headers=ORIGIN, json={
        'tunnel_url': 'probe.invalid', 'client_id': 'cid', 'client_secret': 'csecret',
    })
    assert r.status_code == 200
    assert verified == [('https://probe.invalid', 'cid', 'csecret')]
    expected = {'v': ['1'], 'u': ['https://probe.invalid'], 'i': ['cid'], 's': ['csecret']}
    assert parse_qs(urlsplit(r.get_json()['pair_uri']).query) == expected
    config = client.get('/api/mobile-pair/config', headers=ORIGIN)
    assert parse_qs(urlsplit(config.get_json()['pair_uri']).query) == expected
