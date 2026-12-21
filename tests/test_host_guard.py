"""Host / Origin allowlist (mc/host_guard.py).

Two layers:

  - unit tests on a bare Flask app that has only the guard registered, so each
    rule is pinned in isolation (fast, no `import server`);
  - integration tests against the real `server.app`, proving the hook is
    actually registered, runs BEFORE the passcode gate, and that a plain-text
    POST is no longer parsed as JSON by the routes that used to force it.

The "LAN IP" and "tunnel" cases use made-up addresses/hostnames - nothing here
touches the network or the operator's real enrollment.
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import host_guard  # noqa: E402

TUNNEL = 'ron.example-tunnel.test'


@pytest.fixture(autouse=True)
def _clean_guard(monkeypatch):
    monkeypatch.delenv('MC_ALLOWED_HOSTS', raising=False)
    monkeypatch.delenv('MC_ALLOWED_ORIGINS', raising=False)
    host_guard._reset_for_tests()
    yield
    host_guard._reset_for_tests()


@pytest.fixture
def provider():
    """Mutable stand-in for the remote-access provider."""
    p = SimpleNamespace(hostname=TUNNEL, calls=0)

    def status():
        p.calls += 1
        return SimpleNamespace(hostname=p.hostname)

    p.status = status
    return p


@pytest.fixture
def client(provider):
    app = Flask(__name__)
    app.config['TESTING'] = True
    host_guard.wire(get_remote_provider_fn=lambda: provider)
    app.before_request(host_guard.check_request)

    @app.route('/x', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
    def x():
        return jsonify(ok=True)

    yield app.test_client()
    host_guard.wire(get_remote_provider_fn=lambda: None)


def _get(c, host, **headers):
    return c.get('/x', headers={'Host': host, **headers})


def _post(c, host='localhost:5199', **headers):
    return c.post('/x', headers={'Host': host, **headers}, json={})


# ── Host allowlist ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('host', [
    'other.example:5199', 'evil.com', 'localhost.evil.com:5199',
    '127.0.0.1.evil.com', 'evil.com:5199', 'localhost-evil.com',
])
def test_foreign_host_is_403_with_a_message_naming_the_setting(client, host):
    r = _get(client, host)
    assert r.status_code == 403
    body = r.get_json()
    assert body['error'] == 'host_not_allowed'
    assert 'MC_ALLOWED_HOSTS' in body['message']
    assert 'allowed_hosts' in body['message']


@pytest.mark.parametrize('raw', [
    'localhost@evil.com', 'evil.com:5199@localhost', 'localhost:5199/../x',
    'localhost:notaport', 'a:b:c', 'localhost:99999', '', ' ', '[::1', '[::1]x',
    'local host', 'localhost\\evil.com', 'localhost?x', 'a' * 300,
])
def test_malformed_host_values_do_not_parse(raw):
    # Some of these cannot even be sent through the test client, so pin the
    # parser directly: anything that is not a plain host[:port] is refused.
    assert host_guard._split_host(raw) is None


@pytest.mark.parametrize('raw,expect', [
    ('localhost:5199', ('localhost', 5199)),
    ('LocalHost.', ('localhost', None)),
    ('[::1]:5199', ('::1', 5199)),
    ('[::1]', ('::1', None)),
    ('192.168.1.5', ('192.168.1.5', None)),
])
def test_host_values_parse(raw, expect):
    assert host_guard._split_host(raw) == expect


@pytest.mark.parametrize('host', [
    'localhost', 'localhost:5199', 'LOCALHOST:5199', 'localhost.:5199',
    '127.0.0.1', '127.0.0.1:5199', '127.1.2.3:5199',
    '[::1]', '[::1]:5199', 'tauri.localhost', 'app.localhost:5199',
])
def test_loopback_hosts_ok(client, host):
    assert _get(client, host).status_code == 200


@pytest.mark.parametrize('host', [
    '192.168.1.50:5199', '10.0.2.2:5199', '172.16.0.9', '100.64.1.2:5199',
    '[fe80::1]:5199', '[fd00::5]:5199',
])
def test_ip_literal_hosts_ok(client, host):
    # LAN-by-IP phones, the Android emulator alias, VPN addresses. An IP literal
    # is not a re-pointable name.
    assert _get(client, host).status_code == 200


def test_machine_hostname_ok(client, monkeypatch):
    monkeypatch.setattr(host_guard.socket, 'gethostname', lambda: 'DESKTOP-ABC123')
    monkeypatch.setattr(host_guard.socket, 'getfqdn', lambda: 'DESKTOP-ABC123.lan')
    host_guard._reset_for_tests()
    assert _get(client, 'desktop-abc123:5199').status_code == 200
    assert _get(client, 'DESKTOP-ABC123.local:5199').status_code == 200
    assert _get(client, 'desktop-abc123.lan:5199').status_code == 200
    assert _get(client, 'other-box:5199').status_code == 403


def test_tunnel_hostname_ok_and_nothing_else(client):
    assert _get(client, TUNNEL).status_code == 200
    assert _get(client, TUNNEL.upper() + ':443').status_code == 200
    assert _get(client, 'other.example-tunnel.test').status_code == 403


def test_tunnel_hostname_enrolled_after_first_lookup_is_picked_up(client, provider):
    provider.hostname = None
    assert _get(client, TUNNEL).status_code == 403
    provider.hostname = TUNNEL
    # Not yet re-looked-up: the miss refresh is rate limited...
    assert _get(client, TUNNEL).status_code == 403
    # ...and picked up once that window has passed.
    host_guard._tunnel_at -= host_guard._TUNNEL_MISS_REFRESH_S + 1
    assert _get(client, TUNNEL).status_code == 200


def test_unknown_host_flood_does_not_hammer_the_provider(client, provider):
    for i in range(50):
        assert _get(client, f'h{i}.evil.test').status_code == 403
    assert provider.calls <= 2


def test_provider_failure_never_breaks_allowed_hosts(client, provider):
    provider.status = lambda: (_ for _ in ()).throw(RuntimeError('keystore locked'))
    assert _get(client, 'localhost:5199').status_code == 200
    assert _get(client, TUNNEL).status_code == 403


def test_no_provider_installed_ok(client):
    host_guard.wire(get_remote_provider_fn=lambda: None)
    host_guard._reset_for_tests()
    assert _get(client, 'localhost').status_code == 200
    assert _get(client, TUNNEL).status_code == 403


def test_env_escape_hatch_for_hosts(client, monkeypatch):
    assert _get(client, 'dash.corp.test:8443').status_code == 403
    monkeypatch.setenv('MC_ALLOWED_HOSTS', ' dash.corp.test , https://other.corp.test:9000/ ')
    assert _get(client, 'dash.corp.test:8443').status_code == 200
    assert _get(client, 'other.corp.test').status_code == 200
    assert _get(client, 'third.corp.test').status_code == 403


def test_config_key_escape_hatch_for_hosts(client, monkeypatch):
    from mc import state
    monkeypatch.setitem(state.CONFIG, 'allowed_hosts', ['cfg.corp.test'])
    assert _get(client, 'cfg.corp.test').status_code == 200
    monkeypatch.setitem(state.CONFIG, 'allowed_hosts', 'a.corp.test, b.corp.test')
    assert _get(client, 'b.corp.test').status_code == 200


def test_foreign_host_refused_on_every_method(client):
    for m in ('post', 'put', 'patch', 'delete'):
        r = getattr(client, m)('/x', headers={'Host': 'other.example:5199'})
        assert r.status_code == 403, m


def test_refusals_are_logged_once_per_value(client, capsys):
    for _ in range(5):
        _get(client, 'other.example:5199')
    out = capsys.readouterr().out
    assert out.count('[host-guard] refused') == 1
    assert 'other.example' in out


# ── Origin check on state-changing methods ───────────────────────────────────

@pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
def test_foreign_origin_on_state_change_is_403(client, method):
    r = getattr(client, method)('/x', headers={
        'Host': 'localhost:5199', 'Origin': 'https://evil.example'})
    assert r.status_code == 403
    body = r.get_json()
    assert body['error'] == 'origin_not_allowed'
    assert 'MC_ALLOWED_ORIGINS' in body['message']
    assert 'allowed_origins' in body['message']


@pytest.mark.parametrize('origin', [
    'null', 'https://evil.example', 'http://evil.example:5199',
    'http://localhost.evil.example', 'http://203.0.113.9:5199',
    'http://192.168.1.50:8080',        # same IP, other port: cross-origin
    'file://', 'chrome-extension://abcdef', 'tauri://evil.example',
    'capacitor://evil.example', 'http://localhost@evil.example',
])
def test_hostile_origins_rejected_on_post(client, origin):
    r = _post(client, 'localhost:5199', Origin=origin)
    assert r.status_code == 403, origin


@pytest.mark.parametrize('origin', [
    'http://localhost:5199', 'http://localhost', 'https://localhost',
    'http://127.0.0.1:5199', 'http://[::1]:5199',
    'tauri://localhost', 'http://tauri.localhost', 'https://tauri.localhost',
    'capacitor://localhost', 'ionic://localhost',
])
def test_own_shell_and_loopback_origins_ok(client, origin):
    assert _post(client, 'localhost:5199', Origin=origin).status_code == 200


def test_same_origin_lan_ip_and_tunnel_ok(client):
    assert _post(client, '192.168.1.50:5199', Origin='http://192.168.1.50:5199').status_code == 200
    assert _post(client, '10.0.2.2:5199', Origin='http://10.0.2.2:5199').status_code == 200
    assert _post(client, TUNNEL, Origin=f'https://{TUNNEL}').status_code == 200
    # tunnel origin hitting loopback host (e.g. a shell pointed at localhost)
    assert _post(client, 'localhost:5199', Origin=f'https://{TUNNEL}').status_code == 200


def test_shell_origin_against_lan_ip_host_ok(client):
    assert _post(client, '192.168.1.50:5199', Origin='capacitor://localhost').status_code == 200
    assert _post(client, '192.168.1.50:5199', Origin='http://localhost').status_code == 200


def test_no_origin_is_allowed(client):
    assert _post(client, 'localhost:5199').status_code == 200
    assert _post(client, '127.0.0.1:5199').status_code == 200


def test_empty_origin_is_treated_as_no_origin(client):
    # A browser never sends an empty Origin; only a non-browser client does.
    assert _post(client, 'localhost:5199', Origin='').status_code == 200
    # ...and it does not dodge the cross-site metadata check.
    r = _post(client, 'localhost:5199', Origin='', **{'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert r.get_json()['error'] == 'cross_site_request'


def test_foreign_origin_on_get_is_allowed(client):
    # Deliberate: a foreign-Origin GET is a CORS read whose response the browser
    # already cannot expose (add_cors_headers never reflects it), and a
    # cross-site <img>/navigation GET carries no Origin to inspect at all.
    # Refusing it would add breakage risk and no protection; the Host check is
    # what stops foreign-named reads.
    assert _get(client, 'localhost:5199', Origin='https://evil.example').status_code == 200


def test_cross_site_fetch_metadata_without_origin_is_refused_on_post(client):
    r = _post(client, 'localhost:5199', **{'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert r.get_json()['error'] == 'cross_site_request'


@pytest.mark.parametrize('site', ['same-origin', 'same-site', 'none'])
def test_other_fetch_metadata_values_ok(client, site):
    assert _post(client, 'localhost:5199', **{'Sec-Fetch-Site': site}).status_code == 200


def test_cross_site_fetch_metadata_with_allowed_origin_ok(client):
    # A Tauri/Capacitor webview is "cross-site" to http://localhost:5199 and
    # sends its Origin: the Origin decides.
    r = _post(client, 'localhost:5199', Origin='tauri://localhost',
              **{'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 200


def test_cross_site_get_navigation_still_allowed(client):
    assert _get(client, 'localhost:5199', **{'Sec-Fetch-Site': 'cross-site'}).status_code == 200


def test_origin_escape_hatch(client, monkeypatch):
    assert _post(client, Origin='https://dash.corp.test').status_code == 403
    monkeypatch.setenv('MC_ALLOWED_ORIGINS', 'https://dash.corp.test, bare.corp.test')
    assert _post(client, Origin='https://dash.corp.test').status_code == 200
    assert _post(client, Origin='http://dash.corp.test').status_code == 403   # scheme matters
    assert _post(client, Origin='http://bare.corp.test:8080').status_code == 200
    assert _post(client, Origin='https://other.corp.test').status_code == 403


def test_allowed_host_is_also_an_allowed_origin_host(client, monkeypatch):
    monkeypatch.setenv('MC_ALLOWED_HOSTS', 'dash.corp.test')
    assert _post(client, Origin='https://dash.corp.test').status_code == 200


# ── integration: the real app ────────────────────────────────────────────────

@pytest.fixture
def real(tmp_path, monkeypatch):
    import server
    from mc.blueprints import local_auth as la
    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    host_guard._reset_for_tests()
    server.app.config['TESTING'] = True
    return server.app.test_client()


def test_guard_is_registered_before_the_passcode_gate():
    import server
    funcs = [f.__name__ for f in server.app.before_request_funcs[None]]
    assert '_host_origin_guard' in funcs and '_local_auth_gate' in funcs
    assert funcs.index('_host_origin_guard') < funcs.index('_local_auth_gate')
    assert funcs.index('_host_origin_guard') == 0


def test_real_app_foreign_host_refused_even_from_loopback(real):
    # A loopback peer is exempt from the passcode gate, so the Host check is
    # the only thing that can refuse this.
    r = real.get('/api/schedules', headers={'Host': 'other.example:5199'},
                 environ_base={'REMOTE_ADDR': '127.0.0.1'})
    assert r.status_code == 403
    assert r.get_json()['error'] == 'host_not_allowed'


@pytest.mark.parametrize('host', ['localhost:5199', '127.0.0.1:5199', '[::1]:5199'])
def test_real_app_loopback_hosts_still_served(real, host):
    r = real.get('/api/schedules', headers={'Host': host},
                 environ_base={'REMOTE_ADDR': '127.0.0.1'})
    assert r.status_code == 200


def test_real_app_default_test_client_host_still_works(real):
    # Every other test in the suite relies on the test client's default Host.
    assert real.get('/api/schedules').status_code == 200


def test_real_app_static_and_index_served_for_allowed_host(real):
    assert real.get('/', headers={'Host': '127.0.0.1:5199'}).status_code == 200
    assert real.get('/', headers={'Host': 'other.example:5199'}).status_code == 403


def test_real_app_cross_origin_post_refused_before_the_route_runs(real, monkeypatch):
    monkeypatch.delenv('MC_GUARD_TEST_KEY', raising=False)
    r = real.post('/api/agent/provider/qwen/env',
                  headers={'Origin': 'https://evil.example', 'Content-Type': 'text/plain'},
                  data=json.dumps({'key': 'MC_GUARD_TEST_KEY', 'value': 'pwned'}))
    assert r.status_code == 403
    assert 'MC_GUARD_TEST_KEY' not in os.environ


# ── force=True removed: non-JSON content types are not parsed as JSON ────────

# The dashboard's own page. The provider route also refuses callers that are not
# a person at the dashboard, and that check reads Origin.
_PAGE = {'Origin': 'http://localhost'}


def _provider_name():
    from mc import agent_runtime as ar
    return next(iter(ar._RUNTIMES))


def test_provider_env_text_plain_body_is_not_parsed(real, monkeypatch):
    # Before the fix this wrote MC_GUARD_TEST_KEY into os.environ and
    # data/provider_env.json from a body a cross-site form can send.
    monkeypatch.delenv('MC_GUARD_TEST_KEY', raising=False)
    r = real.post(f'/api/agent/provider/{_provider_name()}/env',
                  headers={'Content-Type': 'text/plain', **_PAGE},
                  data=json.dumps({'key': 'MC_GUARD_TEST_KEY', 'value': 'pwned'}))
    assert r.status_code == 400
    assert 'MC_GUARD_TEST_KEY' not in os.environ


def test_provider_env_json_body_still_works(real, monkeypatch):
    monkeypatch.setenv('MC_GUARD_TEST_KEY', '')  # so monkeypatch restores it
    r = real.post(f'/api/agent/provider/{_provider_name()}/env',
                  headers=_PAGE, json={'key': 'MC_GUARD_TEST_KEY', 'value': 'ok'})
    assert r.status_code == 200
    assert os.environ.get('MC_GUARD_TEST_KEY') == 'ok'
    real.post(f'/api/agent/provider/{_provider_name()}/env',
              headers=_PAGE, json={'key': 'MC_GUARD_TEST_KEY', 'value': ''})


def test_session_delete_text_plain_body_is_not_parsed(real):
    r = real.post('/api/project/nope/agent/session', headers={'Content-Type': 'text/plain'},
                  data=json.dumps({'session_id': 'abc'}))
    assert r.status_code == 400
    assert r.get_json()['error'] == 'session_id required'


def test_plans_delete_text_plain_body_is_rejected(real):
    r = real.post('/api/plans/delete', headers={'Content-Type': 'text/plain'},
                  data=json.dumps({'paths': ['x']}))
    assert r.status_code in (400, 415)


def test_popout_and_diag_text_plain_body_is_not_parsed(real):
    r = real.post('/api/popout/claim', headers={'Content-Type': 'text/plain'},
                  data=json.dumps({'session_id': 's1'}))
    assert r.status_code == 400
    r = real.post('/api/popout/release', headers={'Content-Type': 'text/plain'},
                  data=json.dumps({'session_id': 's1'}))
    assert r.status_code == 400


def test_frontend_callers_of_the_unforced_routes_send_json():
    # The routes above no longer accept text/plain, so every static caller must
    # declare application/json (Blob type for sendBeacon).
    # mobile.js posts the viewport diag with fetch now, so only fetch is pinned.
    static = PROJECT_ROOT / 'static' / 'js'
    # (file, text that opens the request, how many times it must appear)
    expect = [
        ('agent-log.js', "'/api/plans/delete', {", 2),
        ('provider-auth.js', "/env`, {", 1),
        ('server-answer.js', "fetchFailFast(API_BASE + path, {", 1),  # askServer: closing a chat
        ('mobile.js', "fetch('/api/diag/viewport', {", 1),
        ('modal-manager.js', "async function _popoutSlot", 1),
        ('modal-manager.js', "new Blob([JSON.stringify({ session_id: sid })], { type: 'application/json' })", 1),
    ]
    for fname, marker, count in expect:
        src = (static / fname).read_text(encoding='utf-8')
        assert src.count(marker) == count, (fname, marker, src.count(marker))
        i = 0
        while (i := src.find(marker, i)) != -1:
            window = src[i:i + 260]
            assert "application/json" in window, (fname, marker, window)
            i += len(marker)


# ── hardening found in security review (Wren) ────────────────────────────────

@pytest.mark.parametrize('raw', ['localhost:\xb2', 'localhost:٣', '[::1]:\xb9'])
def test_non_ascii_digit_ports_are_refused_not_a_500(client, raw):
    assert host_guard._split_host(raw) is None
    r = client.get('/x', headers={'Host': 'localhost:5199', 'Origin': 'http://localhost:\xb2'})
    assert r.status_code == 200  # GET: Origin is not checked
    r = client.post('/x', headers={'Host': 'localhost:5199', 'Origin': 'http://localhost:\xb2'}, json={})
    assert r.status_code == 403


def test_keystore_blip_keeps_the_tunnel_hostname(client, provider):
    assert _get(client, TUNNEL).status_code == 200
    host_guard._tunnel_at = float('-inf')            # force the next lookup
    provider.status = lambda: SimpleNamespace(
        hostname=None, error_code='tunnel_keystore_unavailable')
    assert _get(client, TUNNEL).status_code == 200   # last good answer kept
    # a real "not enrolled" (no error code) still drops it
    provider.status = lambda: SimpleNamespace(hostname=None, error_code=None)
    host_guard._tunnel_at = float('-inf')
    assert _get(client, TUNNEL).status_code == 403


def test_log_path_is_escaped_so_it_cannot_forge_lines(client, capsys):
    client.get('/x%0aFAKE', headers={'Host': 'other.example'})
    client.get('/x\nFAKE [host-guard] refused', headers={'Host': 'other2.example'})
    out = capsys.readouterr().out
    assert all(l.startswith('[host-guard]') for l in out.splitlines() if l)


def test_varying_the_host_cannot_flood_the_log(client, capsys):
    for i in range(200):
        _get(client, f'r{i}.evil.test')
    out = capsys.readouterr().out
    assert out.count('[host-guard] refused') == host_guard._LOG_BURST
