"""Claude sign-in end date: parse, window, one email per date, engine scope.

Claude Code 2.1.318 added `loginExpiresAt` (claude auth status) and
`credential_expires_at` (stream-json result events). See mc/login_expiry.py.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest

from mc import login_expiry as le

EXP = '2026-11-21T06:27:24.142Z'
EXP_DT = datetime(2026, 11, 21, 6, 27, 24, 142000, tzinfo=timezone.utc)
LATER = '2027-02-01T00:00:00.000Z'


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setattr(le, 'STATE_PATH', tmp_path / 'claude_login_expiry.json')
    # Never read the operator's real kill switch / home.
    monkeypatch.setattr(le.Path, 'home', classmethod(lambda cls: tmp_path))
    yield tmp_path


class Mail:
    def __init__(self, ok=True):
        self.sent = []
        self.ok = ok

    def __call__(self, subject, body):
        self.sent.append((subject, body))
        return self.ok


# ── parsing ────────────────────────────────────────────────────────────────

def test_parse_auth_status_present():
    assert le.parse_auth_status_json(json.dumps({'loggedIn': True, 'loginExpiresAt': EXP})) == EXP


def test_parse_auth_status_absent_or_malformed():
    assert le.parse_auth_status_json(json.dumps({'loggedIn': True})) is None
    assert le.parse_auth_status_json(json.dumps({'loginExpiresAt': 'soon'})) is None
    assert le.parse_auth_status_json(json.dumps({'loginExpiresAt': 12345})) is None
    assert le.parse_auth_status_json(json.dumps({'loginExpiresAt': None})) is None
    assert le.parse_auth_status_json('not json') is None
    assert le.parse_auth_status_json('[]') is None
    assert le.parse_auth_status_json(None) is None


def test_parse_result_event_present_absent_malformed():
    assert le.parse_result_event({'type': 'result', 'credential_expires_at': EXP}) == EXP
    assert le.parse_result_event({'type': 'result'}) is None
    assert le.parse_result_event({'credential_expires_at': 'garbage'}) is None
    assert le.parse_result_event({'credential_expires_at': ''}) is None
    assert le.parse_result_event({'credential_expires_at': {'x': 1}}) is None
    assert le.parse_result_event('x') is None


def test_offset_form_normalised_to_utc():
    assert le.parse_expiry('2026-11-21T08:27:24.142+02:00') == EXP


# ── recording ──────────────────────────────────────────────────────────────

def test_unknown_never_clears_known_value():
    assert le.record(EXP) == EXP
    assert le.record(None) == EXP
    assert le.record('garbage') == EXP
    assert le.record({'x': 1}) == EXP
    assert le.notice(EXP_DT - timedelta(days=1)) is not None


def test_newest_date_wins_older_ignored():
    le.record(EXP)
    assert le.record(LATER) == LATER
    assert le.record(EXP) == LATER


def test_persists_across_restart(tmp_path):
    le.record(EXP)
    le._mem.clear()  # a "restart" keeps only the file
    assert json.loads((tmp_path / 'claude_login_expiry.json').read_text())['expires_at'] == EXP
    assert le.notice(EXP_DT - timedelta(days=1))['expires_at'] == EXP


# ── window ─────────────────────────────────────────────────────────────────

def test_unknown_gives_no_notice():
    assert le.notice(EXP_DT) is None


def test_window_boundary():
    le.record(EXP)
    ten = timedelta(days=10)
    assert le.notice(EXP_DT - ten - timedelta(seconds=1)) is None
    inside = le.notice(EXP_DT - ten)
    assert inside is not None and inside['expired'] is False
    assert '2026-11-21 06:27 UTC' in inside['text']
    assert 'Press Renew' in inside['text']
    assert 'ends' in inside['text']


def test_past_expiry_says_ended():
    le.record(EXP)
    n = le.notice(EXP_DT + timedelta(days=3))
    assert n['expired'] is True
    assert 'ended' in n['text'] and 'ends' not in n['text']
    assert 'Press Renew' in n['text']


def test_goes_quiet_ten_days_after_the_date():
    """Somebody who moved to an API key never records a later date."""
    le.record(EXP)
    ten = timedelta(days=10)
    assert le.notice(EXP_DT + ten - timedelta(seconds=1))['expired'] is True
    assert le.notice(EXP_DT + ten) is None
    mail = Mail()
    assert le.notify_once(EXP_DT + timedelta(days=40), sender=mail) is False and mail.sent == []


def test_notice_clears_when_newer_date_recorded():
    le.record(EXP)
    now = EXP_DT - timedelta(days=2)
    assert le.notice(now) is not None
    le.record(LATER)
    assert le.notice(now) is None


# ── email: once per date ───────────────────────────────────────────────────

def test_no_mail_outside_window_or_when_unknown():
    mail = Mail()
    assert le.notify_once(EXP_DT, sender=mail) is False
    le.record(EXP)
    assert le.notify_once(EXP_DT - timedelta(days=11), sender=mail) is False
    assert mail.sent == []


def test_one_mail_per_date_across_runs_and_restart():
    mail = Mail()
    le.record(EXP)
    now = EXP_DT - timedelta(days=5)
    assert le.notify_once(now, sender=mail) is True
    assert le.notify_once(now, sender=mail) is False
    assert le.notify_once(now + timedelta(days=1), sender=mail) is False
    le._mem.clear()  # restart: dedupe state is on disk
    assert le.notify_once(now + timedelta(days=2), sender=mail) is False
    assert len(mail.sent) == 1
    assert 'ends soon' in mail.sent[0][0]
    assert '2026-11-21 06:27 UTC' in mail.sent[0][1]


def test_new_date_rearms():
    mail = Mail()
    le.record(EXP)
    assert le.notify_once(EXP_DT - timedelta(days=5), sender=mail) is True
    le.record(LATER)
    later_dt = datetime(2027, 2, 1, tzinfo=timezone.utc)
    assert le.notify_once(later_dt - timedelta(days=5), sender=mail) is True
    assert len(mail.sent) == 2


def test_after_expiry_mail_is_ended_wording():
    mail = Mail()
    le.record(EXP)
    assert le.notify_once(EXP_DT + timedelta(days=1), sender=mail) is True
    assert 'ended' in mail.sent[0][0]


def test_mail_paused_sends_nothing_and_retries_after_unpause(_state):
    mail = Mail()
    le.record(EXP)
    (_state / '.clayrune').mkdir()
    (_state / '.clayrune' / 'mail_paused').write_text('')
    now = EXP_DT - timedelta(days=5)
    assert le.notify_once(now, sender=mail) is False
    assert mail.sent == []
    (_state / '.clayrune' / 'mail_paused').unlink()
    assert le.notify_once(now, sender=mail) is True


def test_failed_send_is_retried():
    le.record(EXP)
    now = EXP_DT - timedelta(days=5)
    assert le.notify_once(now, sender=Mail(ok=False)) is False
    good = Mail()
    assert le.notify_once(now, sender=good) is True
    assert len(good.sent) == 1


# ── result-event hook ──────────────────────────────────────────────────────

def _join():
    for t in list(le._threads):
        t.join(5)
    le._threads.clear()


def _result(exp=EXP):
    ev = {'type': 'result', 'subtype': 'success', 'is_error': False}
    if exp is not None:
        ev['credential_expires_at'] = exp
    return ev


def test_hook_unattended_run_mails_once_over_repeated_runs():
    mail = Mail()
    now = EXP_DT - timedelta(days=4)
    for _ in range(3):
        le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: False,
                             now=now, sender=mail)
    _join()
    assert len(mail.sent) == 1


def test_hook_attended_run_records_but_does_not_mail():
    mail = Mail()
    now = EXP_DT - timedelta(days=4)
    le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: True,
                         now=now, sender=mail)
    _join()
    assert mail.sent == []
    assert le.notice(now)['expires_at'] == EXP


def test_hook_event_without_field_uses_known_date_and_never_raises():
    mail = Mail()
    le.record(EXP)
    now = EXP_DT - timedelta(days=4)
    le.note_result_event({'provider': 'claude'}, _result(None), attended_fn=lambda s: False,
                         now=now, sender=mail)
    le.note_result_event({'provider': 'claude'}, 'junk', attended_fn=lambda s: False,
                         now=now, sender=mail)
    _join()
    assert len(mail.sent) == 1


def test_hook_non_claude_engine_ignored():
    mail = Mail()
    for prov in ('codex', 'gemini', 'qwen'):
        le.note_result_event({'provider': prov}, _result(), attended_fn=lambda s: False,
                             now=EXP_DT - timedelta(days=1), sender=mail)
    _join()
    assert mail.sent == []
    assert le.notice(EXP_DT - timedelta(days=1)) is None


# ── routes ─────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_real_codex_probe(monkeypatch, tmp_path):
    # Same stub tests/test_agent_routes.py uses: never run the operator's codex.
    from conftest import stub_codex_auth_state, stub_codex_models_cache
    stub_codex_auth_state(monkeypatch)
    stub_codex_models_cache(monkeypatch, tmp_path)


@pytest.fixture()
def client():
    import server
    server.app.config['TESTING'] = True
    return server.app.test_client()


def test_provider_auth_route_returns_login_expires_at(client, monkeypatch):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, '_merge_registry_path', lambda: None)
    monkeypatch.setattr(ar, '_reconcile_claude_cli_not_found', lambda: False)
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(
            {'loggedIn': True, 'loginExpiresAt': EXP}), stderr='')
    monkeypatch.setattr(ar.subprocess, 'run', fake_run)
    body = client.get('/api/agent/provider/claude/auth').get_json()
    assert body['login_expires_at'] == EXP
    # Among the calls, not first: subprocess.run is replaced for the whole process, so a
    # `--version` probe from another thread can land in the list too.
    assert ['auth', 'status'] in [argv[1:] for argv in calls]


def test_provider_auth_route_old_cli_is_unknown(client, monkeypatch):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, '_merge_registry_path', lambda: None)
    monkeypatch.setattr(ar, '_reconcile_claude_cli_not_found', lambda: False)
    monkeypatch.setattr(ar.subprocess, 'run', lambda argv, **kw: subprocess.CompletedProcess(
        argv, 0, stdout=json.dumps({'loggedIn': True}), stderr=''))
    assert client.get('/api/agent/provider/claude/auth').get_json()['login_expires_at'] is None


def test_provider_auth_route_cli_failure_keeps_known_value(client, monkeypatch):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, '_merge_registry_path', lambda: None)
    monkeypatch.setattr(ar, '_reconcile_claude_cli_not_found', lambda: False)
    le.record(EXP)

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 10)
    monkeypatch.setattr(ar.subprocess, 'run', boom)
    assert client.get('/api/agent/provider/claude/auth').get_json()['login_expires_at'] == EXP


def test_other_engines_do_not_read_claude_cli(client, monkeypatch):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, '_merge_registry_path', lambda: None)
    called = []
    monkeypatch.setattr(ar, '_read_claude_login_expiry', lambda: called.append(1))
    body = client.get('/api/agent/provider/codex/auth').get_json()
    assert called == []
    assert body['login_expires_at'] is None


def test_auth_status_route_carries_notice_only_for_claude(client, monkeypatch):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, '_reconcile_claude_cli_not_found', lambda: False)
    le.record((datetime.now(timezone.utc) + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M:%S.000Z'))
    claude = client.get('/api/agent/claude/auth-status').get_json()
    assert claude['login_expiry']['expired'] is False
    assert 'Press Renew' in claude['login_expiry']['text']
    assert 'login_expiry' not in client.get('/api/agent/codex/auth-status').get_json()


# ── mail never blocks the stream reader ────────────────────────────────────

def test_hook_returns_promptly_while_send_blocks_then_one_send():
    gate, started, sent = threading.Event(), threading.Event(), []

    def slow(subject, body):
        started.set()
        gate.wait(5)
        sent.append(subject)
        return True
    now = EXP_DT - timedelta(days=4)
    le.record(EXP)
    t0 = time.monotonic()
    le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: False,
                         now=now, sender=slow)
    assert time.monotonic() - t0 < 1
    assert started.wait(2)
    # claim was taken synchronously: a second near-simultaneous event sends nothing
    le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: False,
                         now=now, sender=slow)
    gate.set()
    _join()
    assert len(sent) == 1
    assert json.loads(le.STATE_PATH.read_text())['notified_for'] == EXP


def test_background_failure_and_exception_release_the_claim():
    now = EXP_DT - timedelta(days=4)
    le.record(EXP)

    def boom(subject, body):
        raise RuntimeError('smtp down')
    for sender in (Mail(ok=False), boom):
        le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: False,
                             now=now, sender=sender)
        _join()
        assert 'notified_for' not in json.loads(le.STATE_PATH.read_text())
    good = Mail()
    le.note_result_event({'provider': 'claude'}, _result(), attended_fn=lambda s: False,
                         now=now, sender=good)
    _join()
    assert len(good.sent) == 1


# ── Needs-you row has no dead control ──────────────────────────────────────
# tests/ is pytest only, so these
# read the sources. Rendered behaviour: tools/smoke/login-expiry-renew.mjs.

_JS = Path(__file__).resolve().parent.parent / 'static' / 'js'


def test_renew_uses_the_sign_in_path_every_device_has():
    pa = (_JS / 'provider-auth.js').read_text(encoding='utf-8')
    renew = pa.split('async function loginExpiryRenew')[1].split('\n}')[0]
    assert "settingsProviderTerminalLogin('claude', null, { dialog: true })" in renew
    items = pa.split('function loginExpiryAttentionItems')[1].split('\n}')[0]
    assert "action: 'Renew'" in items
    assert '_loginExpiryHostLocal' not in pa and 'location.hostname' not in pa


def test_the_sign_in_link_never_lands_in_a_prompt_without_a_code_box():
    pa = (_JS / 'provider-auth.js').read_text(encoding='utf-8')
    assert 'window.prompt' not in pa


def test_row_handlers_call_renew():
    for name, marker in (('mobile.js', "pid === '__login_expiry__'"),
                         ('feed.js', "projectId === '__login_expiry__'")):
        src = (_JS / name).read_text(encoding='utf-8')
        line = next(l for l in src.splitlines() if marker in l)
        assert 'loginExpiryRenew()' in line
