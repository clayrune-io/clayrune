"""One port rule for every path that starts the remote-access tunnel.

All traffic of the tunnel goes to MC_LOCAL_PORT, and a connector started from a
server on another port ends the real server's (reap_orphans). boot() already
refused; resume and both enrollment completions did not. They all ask
mc_remote.config.port_problem() now.

Nothing here touches the OS keystore, the network or cloudflared: the
supervisor is a stand-in and the keystore calls are replaced.
"""
from __future__ import annotations

import time

import pytest

import mc_remote
from mc_remote import config, device_keys, enrollment, tunnel_supervisor
from mc_remote.provider_impl import ClayruneProvider

TUNNEL = config.MC_LOCAL_PORT
OTHER = TUNNEL + 101


@pytest.fixture
def started(monkeypatch):
    """Records every request to start the tunnel; keystore is a stand-in."""
    class Calls(list):
        saved: list

    calls = Calls()
    calls.saved = []
    monkeypatch.setattr(tunnel_supervisor, "maybe_start",
                        lambda **kw: calls.append("maybe_start") or True)
    monkeypatch.setattr(tunnel_supervisor, "ensure_connected",
                        lambda **kw: calls.append("ensure_connected") or True)
    monkeypatch.setattr(device_keys, "is_enrolled", lambda: True)
    monkeypatch.setattr(device_keys, "store_identity",
                        lambda ident, priv: calls.saved.append(ident))
    monkeypatch.setattr(config, "_server_port", None, raising=False)
    return calls


def _on(monkeypatch, port):
    monkeypatch.setattr(config, "_server_port", port, raising=False)


def test_the_rule_names_both_ports():
    msg = config.port_problem(OTHER)
    assert str(OTHER) in msg and str(TUNNEL) in msg
    assert config.port_problem(TUNNEL) is None


def test_resume_on_the_wrong_port_errors_and_starts_nothing(started, monkeypatch):
    _on(monkeypatch, OTHER)
    with pytest.raises(RuntimeError) as e:
        ClayruneProvider().resume()
    assert str(OTHER) in str(e.value) and str(TUNNEL) in str(e.value)
    assert started == []


def test_resume_on_the_tunnel_port_still_starts(started, monkeypatch):
    _on(monkeypatch, TUNNEL)
    ClayruneProvider().resume()
    assert started == ["ensure_connected"]


def test_resume_route_answers_409_wrong_port(started, monkeypatch):
    from flask import Flask
    from mc.blueprints import remote_routes
    _on(monkeypatch, OTHER)
    monkeypatch.setattr(remote_routes, "_get_remote_provider", lambda: ClayruneProvider())
    app = Flask(__name__)
    with app.test_request_context("/api/remote/resume", method="POST"):
        fn = remote_routes.remote_resume
        fn = getattr(fn, "__wrapped__", fn)
        body, status = fn()
    assert status == 409
    data = body.get_json()
    assert data["error"] == "wrong_port"
    assert str(OTHER) in data["message"] and str(TUNNEL) in data["message"]
    assert started == []


CALLBACK = dict(enrollment_token="tok", username="someone", device_id="dev1",
                hostname=f"someone.{config.PLATFORM_DOMAIN}")


def _begin():
    nonce = "n" * 40
    enrollment._pending[nonce] = enrollment._PendingEnrollment(
        device_pub_b64="pub", device_priv_b64="priv", created_at=time.time())
    return nonce


def test_callback_enrollment_on_the_wrong_port_saves_but_does_not_start(started, monkeypatch):
    _on(monkeypatch, OTHER)
    res = enrollment.complete({**CALLBACK, "nonce": _begin()})
    assert res["ok"] is True and len(started.saved) == 1
    assert res["tunnel_started"] is False
    assert str(OTHER) in res["tunnel_note"] and str(TUNNEL) in res["tunnel_note"]
    assert started == []


def test_callback_enrollment_on_the_tunnel_port_starts(started, monkeypatch):
    _on(monkeypatch, TUNNEL)
    res = enrollment.complete({**CALLBACK, "nonce": _begin()})
    assert res["ok"] is True and res["tunnel_started"] is True
    assert started == ["maybe_start"] and len(started.saved) == 1


class _Resp:
    status_code = 200

    def json(self):
        return {"device_id": "dev1", "username": "someone",
                "hostname": f"someone.{config.PLATFORM_DOMAIN}",
                "enrollment_token": "tok"}


def _direct(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp())
    return enrollment.enroll_via_cp(cp_base_url="http://cp.invalid/v1",
                                    email="a@example.invalid", username="someone")


def test_direct_enrollment_on_the_wrong_port_saves_but_does_not_start(started, monkeypatch):
    _on(monkeypatch, OTHER)
    identity, tunnel = _direct(monkeypatch)
    assert identity.device_id == "dev1" and len(started.saved) == 1
    assert tunnel["tunnel_started"] is False
    assert str(OTHER) in tunnel["tunnel_note"] and str(TUNNEL) in tunnel["tunnel_note"]
    assert started == []


def test_direct_enrollment_on_the_tunnel_port_starts(started, monkeypatch):
    _on(monkeypatch, TUNNEL)
    identity, tunnel = _direct(monkeypatch)
    assert tunnel["tunnel_started"] is True
    assert started == ["maybe_start"]


def test_boot_uses_the_same_rule_and_notes_the_port(monkeypatch):
    from mc.blueprints import remote_routes
    monkeypatch.setattr(config, "_server_port", None, raising=False)
    monkeypatch.setattr(remote_routes, "_dev_stub_active", False, raising=False)
    monkeypatch.setattr(mc_remote, "start_connector",
                        lambda: pytest.fail("started on the wrong port"))
    remote_routes.start_remote_connector(OTHER)
    assert config._server_port == OTHER
