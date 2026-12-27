"""Tunnel watchdog — recovery, honest status, and the down alert.

Guards the 2026-08-14 outage: remote access was down for an hour, nothing
restarted it, and nobody was told. The user only noticed because they had a
second way in — on a trip, that would have been days.

The bug was that the watchdog reacted to an EDGE (alive -> dead) starting from
`was_alive = None`. A tunnel that was already dead the first time it looked
recorded "dead" and never fired again. These tests pin the level-triggered
behaviour that replaced it, because the failure is completely silent: everything
keeps running, the loop keeps polling, and the status keeps looking plausible.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc_remote import tunnel_supervisor as ts  # noqa: E402


class FakeCloudflared:
    """Stands in for the cloudflared process handle."""

    def __init__(self, alive: bool):
        self._alive = alive
        self.last_error_value = None

    def is_alive(self) -> bool:
        return self._alive

    def last_error(self):
        return self.last_error_value


@pytest.fixture
def sup(monkeypatch):
    """A supervisor whose loops we drive by hand — no threads, no network."""
    s = ts.TunnelSupervisor()
    monkeypatch.setattr(ts, "_WATCHDOG_INTERVAL_S", 0.01)
    return s


def _run_watchdog_ticks(sup, n: int):
    """Run exactly n watchdog iterations, then cancel."""
    import threading

    def stopper():
        # Let the loop turn n times at ~10ms each, then cancel it.
        time.sleep(0.01 * (n + 2))
        sup._cancel.set()

    t = threading.Thread(target=stopper, daemon=True)
    t.start()
    sup._watchdog_loop()
    t.join(timeout=1)


# ── The regression itself ────────────────────────────────────────────────────

def test_already_dead_at_startup_still_triggers_recovery(sup, monkeypatch):
    """THE BUG. Dead before the watchdog ever saw it alive.

    The old edge-triggered loop needed a True->False transition, so this case —
    supervisor starts (or restarts) while cloudflared is already gone — never
    asked for a re-issue. It polled a corpse every 5s indefinitely.
    """
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=False))
    sup._wake_attest.clear()

    _run_watchdog_ticks(sup, 3)

    assert sup._wake_attest.is_set(), (
        "watchdog never asked the attest loop to re-issue — a tunnel that was "
        "already dead when the loop started is exactly the silent case"
    )
    assert sup._state.cloudflared_down_since is not None


def test_stays_armed_while_it_stays_down(sup, monkeypatch):
    """One uninterrupted outage retries at 60 seconds without waking per poll."""
    cloudflared = FakeCloudflared(alive=False)
    monkeypatch.setattr(ts.cloudflared, "get", lambda: cloudflared)
    monkeypatch.setattr(ts, "_WATCHDOG_INTERVAL_S", 5.0)
    elapsed = 0.0
    wakes = []

    def advance_clock(timeout):
        nonlocal elapsed
        # Consume the previous wake as the attest loop would.
        if sup._wake_attest.is_set():
            wakes.append(elapsed)
            sup._wake_attest.clear()
        elapsed += timeout
        if elapsed > 75:
            sup._cancel.set()

    monkeypatch.setattr(sup._cancel, "wait", advance_clock)
    monkeypatch.setattr(ts.time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(ts.time, "time", lambda: 1000 + elapsed)
    sup._watchdog_loop()

    assert wakes == [5.0, 65.0]
    assert sup._state.cloudflared_down_since == 1005.0


def test_recovery_clears_the_down_state(sup, monkeypatch):
    cf = FakeCloudflared(alive=False)
    monkeypatch.setattr(ts.cloudflared, "get", lambda: cf)
    _run_watchdog_ticks(sup, 2)
    assert sup._state.cloudflared_down_since is not None

    cf._alive = True
    sup._cancel.clear()
    _run_watchdog_ticks(sup, 2)
    assert sup._state.cloudflared_down_since is None
    assert sup._state.down_alert_sent_at is None


def test_healthy_tunnel_never_asks_for_recovery(sup, monkeypatch):
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=True))
    sup._wake_attest.clear()
    _run_watchdog_ticks(sup, 3)
    assert not sup._wake_attest.is_set()
    assert sup._state.cloudflared_down_since is None


# ── Honest status ────────────────────────────────────────────────────────────

def test_status_reports_downtime_not_a_stale_healthy_timestamp(sup, monkeypatch):
    """`last_seen` is the last GOOD attestation, so it keeps looking healthy
    while the tunnel is dead. `down_seconds` is the field that tells the truth,
    and `online` must be False regardless of how good the attestation looked."""
    import datetime as dt

    now = dt.datetime.now(dt.timezone.utc)
    ok = ts.attestation.AttestationOk(
        tunnel_token="t", tunnel_token_id="tid", tunnel_token_expires_at=now,
        next_attestation_after=now, caps={}, directives=[], received_at=now,
    )
    sup._state.last_attestation = ok
    sup._state.cloudflared_down_since = time.time() - 3600
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=False))

    st = sup.status()
    assert st["online"] is False, "attestation looked fine, but the tunnel is dead"
    assert st["cloudflared_alive"] is False
    assert st["down_seconds"] >= 3500, f"downtime not surfaced: {st['down_seconds']}"
    assert st["error_code"] == "tunnel_cloudflared_down"
    assert st["last_seen"] is not None, "last_seen still reads healthy — the trap"


def test_status_has_no_downtime_while_up(sup, monkeypatch):
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=True))
    assert sup.status()["down_seconds"] is None


# ── Down alert ───────────────────────────────────────────────────────────────

def test_no_alert_before_the_threshold(sup, monkeypatch):
    sent = []
    monkeypatch.setattr(sup, "_send_down_alert", lambda *a, **k: sent.append(a))
    sup._maybe_alert_down(time.time() - 30)     # 30s down, threshold is 600s
    time.sleep(0.05)
    assert sent == []


def test_alert_fires_once_per_outage(sup, monkeypatch):
    sent = []
    monkeypatch.setattr(sup, "_send_down_alert", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(ts, "_DOWN_ALERT_AFTER_S", 1.0)
    down_since = time.time() - 60

    for _ in range(5):
        sup._maybe_alert_down(down_since)
    time.sleep(0.2)

    assert len(sent) == 1, (
        f"expected exactly one mail for one outage, got {len(sent)} — an alert "
        f"every watchdog tick is one the user learns to ignore"
    )


def test_next_outage_is_gated_by_the_cooldown(sup, monkeypatch):
    """A tunnel flapping just past the threshold must not mail every cycle."""
    sent = []
    monkeypatch.setattr(sup, "_send_down_alert", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(ts, "_DOWN_ALERT_AFTER_S", 1.0)

    sup._maybe_alert_down(time.time() - 60)
    time.sleep(0.15)
    assert len(sent) == 1

    # Tunnel recovers, then dies again immediately.
    sup._state.down_alert_sent_at = None
    sup._maybe_alert_down(time.time() - 60)
    time.sleep(0.15)
    assert len(sent) == 1, "second outage inside the cooldown still mailed"

    # ...but once the cooldown lapses, a genuine new outage does alert.
    sup._last_alert_wall = time.time() - (ts._DOWN_ALERT_COOLDOWN_S + 1)
    sup._maybe_alert_down(time.time() - 60)
    time.sleep(0.15)
    assert len(sent) == 2, "cooldown expired but the alert stayed suppressed"


def test_permanent_outage_re_nags_after_cooldown(sup, monkeypatch):
    """THE BUG (found 2026-09-09, session 977afb9529eb): `down_alert_sent_at`
    was cleared only when cloudflared came back alive. An outage that NEVER
    recovers never clears it, so the old `if down_alert_sent_at is not None:
    return` blocked every later cooldown check forever — measured: exactly
    one down-alert in 111MB of log despite an outage lasting hours. Fixed by
    gating solely on `_last_alert_wall` (which tracks "time since last mail",
    not "has this outage ever been reported")."""
    sent = []
    monkeypatch.setattr(sup, "_send_down_alert", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(ts, "_DOWN_ALERT_AFTER_S", 1.0)
    monkeypatch.setattr(ts, "_DOWN_ALERT_COOLDOWN_S", 0.2)
    down_since = time.time() - 60

    sup._maybe_alert_down(down_since)
    time.sleep(0.05)
    assert len(sent) == 1

    # Same outage, still down (down_alert_sent_at was never cleared because
    # cloudflared never came back) — a tick right after must stay quiet.
    sup._maybe_alert_down(down_since)
    time.sleep(0.05)
    assert len(sent) == 1, "re-fired inside the cooldown"

    # Cooldown elapses while the SAME outage is still down.
    time.sleep(0.25)
    sup._maybe_alert_down(down_since)
    time.sleep(0.05)
    assert len(sent) == 2, (
        "outage never recovered, so down_alert_sent_at stayed set forever — "
        "the old code read that as 'already alerted, never check again'"
    )


def test_alert_body_is_actionable_and_never_raises(sup):
    """The mail must survive a machine with no mailer configured, and must tell
    someone reading it on a phone what to actually do."""
    captured = {}

    class FakeRun:
        def __call__(self, cmd, **kw):
            captured['cmd'] = cmd
            return sp.CompletedProcess(cmd, 0)

    import subprocess as sp
    orig = sp.run
    sp.run = FakeRun()
    try:
        sup._send_down_alert(3600, "yourname.clayrune.io")
    finally:
        sp.run = orig

    cmd = captured.get('cmd')
    if cmd:  # only asserted when the mailer script exists in this checkout
        joined = " ".join(cmd)
        assert "--subject" in joined and "--body" in joined
        body = cmd[cmd.index("--body") + 1]
        assert "yourname.clayrune.io" in body
        assert "Reconnect" in body, "alert should say how to fix it"


def test_down_alert_reports_failed_mailer_exit(sup, monkeypatch, caplog):
    from subprocess import CompletedProcess

    monkeypatch.setattr(ts.subprocess, 'run',
                        lambda cmd, **kw: CompletedProcess(cmd, 3))
    sup._send_down_alert(3600, 'example.invalid')
    assert 'mailer exited 3' in caplog.text
    assert 'alert sent' not in caplog.text


# ── Reconnect / resume must actually repair ──────────────────────────────────
# Observed live 2026-08-15: cloudflared was dead, the supervisor was still
# running, and POST /api/remote/resume returned {"ok": true} while doing
# absolutely nothing — because it bottomed out in maybe_start(), which returns
# early whenever the supervisor object exists. The user's only self-service
# recovery control was a no-op for the one failure they actually hit.

class _FakeSup:
    def __init__(self, running: bool):
        self._running = running
        self.started = False
        self.kicked = False

    def is_running(self) -> bool:
        return self._running

    def start(self, **kw) -> None:
        self.started = True
        self._running = True

    def kick(self) -> None:
        self.kicked = True


@pytest.fixture
def enrolled(monkeypatch):
    monkeypatch.setattr(ts.device_keys, "load_identity", lambda: object())


def test_ensure_connected_repairs_a_dead_tunnel_under_a_live_supervisor(enrolled, monkeypatch):
    """THE BUG: supervisor running, cloudflared dead. maybe_start() gives up
    here; ensure_connected() must force a re-issue instead."""
    fake = _FakeSup(running=True)
    monkeypatch.setattr(ts, "get", lambda: fake)
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=False))

    assert ts.maybe_start() is False, "precondition: maybe_start does nothing here"
    assert not fake.kicked

    assert ts.ensure_connected() is True
    assert fake.kicked, "Reconnect did not ask for a re-issue — it is still a no-op"


def test_ensure_connected_starts_a_stopped_supervisor(enrolled, monkeypatch):
    fake = _FakeSup(running=False)
    monkeypatch.setattr(ts, "get", lambda: fake)
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=False))
    assert ts.ensure_connected() is True
    assert fake.started and not fake.kicked


def test_ensure_connected_leaves_a_healthy_tunnel_alone(enrolled, monkeypatch):
    fake = _FakeSup(running=True)
    monkeypatch.setattr(ts, "get", lambda: fake)
    monkeypatch.setattr(ts.cloudflared, "get", lambda: FakeCloudflared(alive=True))
    assert ts.ensure_connected() is False
    assert not fake.started and not fake.kicked


def test_ensure_connected_does_nothing_when_not_enrolled(monkeypatch):
    monkeypatch.setattr(ts.device_keys, "load_identity", lambda: None)
    fake = _FakeSup(running=False)
    monkeypatch.setattr(ts, "get", lambda: fake)
    assert ts.ensure_connected() is False
    assert not fake.started


def test_resume_uses_the_repair_path_not_maybe_start(monkeypatch):
    """Pins the wiring: provider.resume() must call ensure_connected(). If a
    refactor points it back at maybe_start(), Reconnect silently rots again."""
    from mc_remote import provider_impl

    calls = []
    monkeypatch.setattr(provider_impl.device_keys, "is_enrolled", lambda: True)
    monkeypatch.setattr(provider_impl.tunnel_supervisor, "ensure_connected",
                        lambda **kw: calls.append("ensure") or True)
    monkeypatch.setattr(provider_impl.tunnel_supervisor, "maybe_start",
                        lambda **kw: calls.append("maybe_start") or False)

    provider_impl.ClayruneProvider().resume()
    assert calls == ["ensure"], f"resume took the wrong path: {calls}"
