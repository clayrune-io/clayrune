"""Which account a Codex run bills and how a key-billed one is started
(docs/CODEX_KEY_BILLING_SPEC.md sections 1, 3, 4 and 7).

The runs here are real child processes of a scripted stand-in for `codex`, taken
through the real dispatch, spawn and reader code. No key, vault or network."""
import json
import re
import subprocess
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from codex_key_fakes import MODEL, SECRET, THREAD, USAGE_LIMIT, snapshot, text_of, world  # noqa: F401
from mc import allowance_state as al
from mc import codex_key_billing as billing
from mc import codex_key_budget as budget
from mc import codex_key_meter as meter
from mc import codex_key_prices as prices
from mc import codex_key_relay as relay
from mc import secrets_store

OK = [{'thread': 1}, {'say': 'hello'}, {'usage': [10_000, 0, 100]}, {'done': {}}]
OK_USD = (10_000 * 2.5 + 100 * 10) / 1e6


def on_key(call):
    """Started for the key: a token of the relay, pointed at the relay, and the
    key itself nowhere in what the process was given."""
    assert SECRET not in json.dumps(call)
    return (call['env'].get('CODEX_API_KEY', '').startswith('clayrune-run-')
            and any(a.startswith('openai_base_url="http://127.0.0.1:') for a in call['argv']))


# ── proof that the weekly allowance is out ───────────────────────────────────

@pytest.mark.parametrize('answer', [
    snapshot(98), snapshot(99), snapshot(99.9), snapshot(None), snapshot('100'),
    snapshot(40, short=100, reached='primary', allowed=False),
    {'rate_limits': None}, {}, None])
def test_no_proof_stays_on_the_subscription(world, answer):
    world.enable()
    if answer is not None:
        billing.note_reading(answer)
    assert billing.decide().kind == 'subscription'


@pytest.mark.parametrize('kw', [{'weekly': 100}, {'weekly': 97, 'reached': 'secondary'},
                                {'weekly': 100, 'allowed': False}])
def test_a_full_or_named_weekly_window_is_proof(world, kw):
    world.enable()
    billing.note_reading(snapshot(**kw))
    assert billing.decide().kind == 'key'


def test_the_weekly_window_is_known_by_its_length_not_its_place(world):
    world.enable()
    snap = snapshot(100)
    lim = snap['rate_limits']
    lim['primary'], lim['secondary'] = lim['secondary'], lim['primary']
    billing.note_reading(snap)
    assert billing.decide().kind == 'key'
    lim['primary']['window_minutes'] = 300
    billing.note_reading(snap)
    assert billing.decide().kind == 'subscription'


def test_a_record_counts_only_when_the_probe_fails_and_its_reset_is_far_off(world):
    world.enable()
    world.exhaust(resets_in=timedelta(days=2))
    assert billing.decide().kind == 'key'
    world.exhaust(resets_in=timedelta(hours=4, minutes=50))
    assert billing.decide().kind == 'subscription', 'that can be the 5-hour limit'
    world.exhaust(status='unverified')
    assert billing.decide().kind == 'subscription'


def test_a_live_answer_that_allows_usage_beats_the_record(world):
    world.enable()
    world.exhaust()
    world.snapshot = snapshot(12, allowed=True)
    assert billing.decide().kind == 'subscription'
    assert al.get('codex') is None


def test_a_live_five_hour_limit_beats_a_weekly_looking_record(world):
    world.enable()
    world.exhaust()
    world.snapshot = snapshot(60, short=100, reached='primary', allowed=False)
    assert billing.decide().kind == 'subscription'


def test_an_ordinary_start_never_asks_the_quota_service(world):
    world.enable()
    world.plan(OK)
    world.run()
    assert world.probes == 0


def test_a_reading_older_than_five_minutes_is_not_used(world):
    world.enable()
    billing.note_reading(snapshot(100))
    world.offset = timedelta(minutes=6)
    assert billing.decide().kind == 'subscription'


def test_a_process_that_is_not_the_server_never_spends(world, monkeypatch):
    world.enable()
    world.exhaust()
    monkeypatch.setattr(budget, '_wired', False)
    assert billing.decide().kind == 'subscription'


# ── bought credits ───────────────────────────────────────────────────────────

def _credits(balance):
    return snapshot(100, allowed=False, credits={'has_credits': balance > 0, 'balance': str(balance)})


def test_bought_credits_keep_the_subscription_until_codex_refuses(world):
    world.enable()
    billing.note_reading(_credits(5))
    assert billing.decide().kind == 'subscription'
    world.exhaust()
    billing.note_reading(_credits(5))
    assert billing.decide().kind == 'key'


def test_only_a_balance_that_rose_after_the_refusal_goes_back_to_the_subscription(world):
    world.enable()
    world.exhaust()
    for same_or_less in (5, 5, 3, 5):
        billing.note_reading(_credits(same_or_less))
        assert billing.decide().kind == 'key'
    assert al.get('codex')['credit_balance'] == 5
    billing.note_reading(_credits(25))
    assert billing.decide().kind == 'subscription'
    assert al.get('codex') is None, 'the refusal is out of date'
    world.exhaust()                                     # they did not help after all
    for _ in range(3):
        billing.note_reading(_credits(25))
        assert billing.decide().kind == 'key', 'one try per purchase'


def test_the_balance_of_a_refusal_is_kept_over_a_restart(world):
    world.enable()
    world.exhaust()
    billing.note_reading(_credits(0))
    assert billing.decide().kind == 'key'
    assert '"credit_balance": 0.0' in al.STATE_PATH.read_text()


@pytest.mark.parametrize('credits,amount', [
    (None, 0), ({}, 0), ({'has_credits': False, 'balance': '0'}, 0), ({'balance': 'x'}, 0),
    ({'balance': 'nan'}, 0), ({'balance': '-3'}, 0), ({'balance': '12.5'}, 12.5),
    ({'has_credits': True}, 1e-6), ({'unlimited': True}, 1e15), ({'balance': 'inf'}, 1e15)])
def test_a_credit_balance_is_always_a_number_that_compares(credits, amount):
    assert billing._credit_balance({'rate_limits': {'credits': credits}}) == amount


# ── subscription runs are untouched ──────────────────────────────────────────

def _argv_env(world, monkeypatch):
    """What reaches the process start for one new chat."""
    import mc.agent_runtime as ar
    seen = {}

    def spawn(cmd, **kw):
        seen.update(kw, cmd=list(cmd))
        raise FileNotFoundError('not started')
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)
    with pytest.raises(Exception):
        world.dispatch()
    seen.pop('deliver')
    return seen


def test_subscription_argv_and_env_are_the_same_with_the_feature_off_and_on(world, monkeypatch):
    off = _argv_env(world, monkeypatch)
    world.enable()
    billing.note_reading(snapshot(98))
    on = _argv_env(world, monkeypatch)

    def stable(seen):       # a per-start temp file name may differ
        return json.loads(re.sub(r'[0-9a-f]{8,}|tmp\w+', 'X', json.dumps(seen, default=str)))
    assert stable(on) == stable(off)
    assert 'cfg' not in on
    assert not any('service_tier' in x or 'context_window' in x for x in on['cmd'])
    assert 'CODEX_API_KEY' not in (on['env'] or {})
    assert world.opened == 0


def test_other_engines_pass_straight_through(world):
    world.enable()
    world.exhaust()
    seen = {}
    proc = billing.spawn_turn(['gemini'], session={}, session_id='x', engine='gemini', cwd='.',
                              env=None, deliver=None,
                              spawn=lambda cmd, **kw: seen.update(kw, cmd=cmd) or 'proc')
    assert proc == 'proc'
    assert seen == {'cmd': ['gemini'], 'session_id': 'x', 'engine': 'gemini', 'cwd': '.',
                    'env': None, 'deliver': None}


def test_an_install_with_its_own_key_is_left_alone(world, monkeypatch):
    world.enable()
    world.exhaust()
    monkeypatch.setenv('CODEX_API_KEY', 'theirs')
    assert billing.decide().kind == 'subscription'
    assert billing.status()['state'] == 'not_applicable'


# ── a run on the key ─────────────────────────────────────────────────────────

def test_a_key_run_is_pinned_metered_and_booked(world):
    world.enable()
    world.exhaust()
    world.plan(OK)
    _handle, session = world.run()
    call, = world.calls()
    assert on_key(call)
    pins = [call['argv'][i + 1] for i, a in enumerate(call['argv']) if a == '-c']
    for pin in ('service_tier="default"', 'features.fast_mode=false',
                'model_context_window=272000', 'web_search="disabled"',
                'features.multi_agent=false', 'features.image_generation=false',
                'features.multi_agent_v2.max_concurrent_threads_per_session=1',
                'shell_environment_policy.exclude=["CODEX_API_KEY"]'):
        assert pin in pins
    assert world.spent() == pytest.approx(OK_USD)
    assert world.ledger()['runs'] == {}
    assert session['status'] != 'error'
    assert 'now runs on your OpenAI API key' in text_of(session)


def test_a_key_success_keeps_the_record_and_the_next_window_is_the_subscription(world):
    world.enable()
    world.exhaust(resets_in=timedelta(days=1))
    world.plan(OK)
    handle, session = world.run()
    assert al.get('codex') is not None, 'the key says nothing about the subscription'
    al._STATE['codex']['resets_at'] = (world.now() - timedelta(minutes=1)).isoformat()
    world.runtime.write_followup(handle, 'go on')
    world.wait(session)
    second = world.calls()[1]
    assert 'CODEX_API_KEY' not in second['env']
    assert not any('context_window' in a for a in second['argv'])
    assert 'on your subscription again' in text_of(session)


def test_a_follow_up_on_the_key_bills_only_its_own_requests(world):
    world.enable()
    world.plan([{'thread': 1}, {'say': 'a'}, {'usage': [200_000, 0, 5_000]}, {'done': {}}], OK)
    handle, session = world.run()                       # the subscription paid for this one
    assert world.spent() is None
    world.exhaust()
    world.runtime.write_followup(handle, 'go on')
    world.wait(session)
    assert 'resume' in world.calls()[1]['argv']
    assert world.spent() == pytest.approx(OK_USD)


def test_the_users_own_shell_exclusions_are_kept(world):
    home = world.tmp / 'codex_home'
    home.mkdir()
    (home / 'config.toml').write_text(
        'service_tier = "priority"\n[shell_environment_policy]\nexclude = ["MY_*"]\n')
    pins = billing.child_config(world.project, {'CODEX_HOME': str(home)})
    assert 'shell_environment_policy.exclude=["CODEX_API_KEY", "MY_*"]' in pins
    assert 'service_tier="default"' in pins


@pytest.mark.parametrize('toml,code', [
    ('openai_base_url = "https://x.test/v1"', 'endpoint'),
    ('model_provider = "other"', 'endpoint'),
    ('[model_providers.openai]\nbase_url = "https://x.test"', 'endpoint'),
    ('[mcp_servers.a]\ncommand = "x"\nenv_vars = ["CODEX_API_KEY"]', 'config'),
    ('not toml [', 'config')])
def test_a_codex_setup_that_could_leak_the_key_is_refused(world, toml, code):
    home = world.tmp / 'codex_home'
    home.mkdir()
    (home / 'config.toml').write_text(toml)
    refusal = billing.child_config(world.project, {'CODEX_HOME': str(home)})
    assert isinstance(refusal, budget.Refusal) and refusal.code == code


# ── refusals start nothing ───────────────────────────────────────────────────

@pytest.mark.parametrize('spoil,code', [
    (lambda w: setattr(w, 'vault_error', secrets_store.VaultLocked('x')), 'vault_locked'),
    (lambda w: setattr(w, 'vault_error', secrets_store.SecretNotFound('x')), 'key_missing'),
    (lambda w: setattr(w, 'vault_error', RuntimeError('x')), 'vault_unreadable'),
    (lambda w: setattr(w, 'version', None), 'key_missing'),
    (lambda w: setattr(w, 'secret', '  '), 'key_missing'),
    (lambda w: budget.save_settings({'cap_usd': 0.5}, confirmed=True), 'cap'),
    (lambda w: budget.ledger_path().write_bytes(b'\0' * 900), 'unreadable'),
    (lambda w: budget.settings_path().write_bytes(b'\0' * 90), 'unreadable'),
    (lambda w: budget.halt('key_rejected', secret_name='openai-codex', secret_version='v1'),
     'halted_key_rejected')])
def test_every_failed_check_refuses_without_starting_codex(world, spoil, code):
    world.enable()
    world.exhaust()
    world.plan(OK)
    spoil(world)
    with pytest.raises(billing.KeyRefused) as e:
        world.dispatch()
    assert e.value.code == code
    assert world.calls() == []
    if code != 'unreadable':
        assert world.ledger()['runs'] == {}, 'nothing may stay held'


def test_an_unpriced_or_unnamed_model_is_refused(world):
    world.enable()
    world.exhaust()
    for model in ('gpt-9', ''):
        with pytest.raises(billing.KeyRefused) as e:
            world.dispatch(model=model)
        assert e.value.code == 'unpriced'
    assert world.calls() == []


def test_the_dispatch_gate_gives_the_same_answers(world):
    assert billing.gate('claude') is None
    assert billing.gate('codex', MODEL) is None         # off
    world.enable()
    assert billing.gate('codex', MODEL) is None         # not proven out
    world.exhaust()
    assert billing.gate('codex', MODEL) == ''
    assert 'no API price' in billing.gate('codex', 'gpt-9')
    world.vault_error = secrets_store.VaultLocked('x')
    assert 'vault is locked' in billing.gate('codex', MODEL)
    assert world.opened == 0, 'a preview never reads the key'


def test_the_real_dispatch_refusal_lets_a_key_run_through(world, monkeypatch):
    import server  # noqa: F401
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(budget, '_data_dir', world.data)
    world.exhaust()
    assert ar._allowance_refusal('codex', user_initiated=False, model=MODEL)
    world.enable()
    assert ar._allowance_refusal('codex', user_initiated=False, model=MODEL) == ''
    budget.save_settings({'cap_usd': 0.1}, confirmed=True)
    assert 'cap is reached' in ar._allowance_refusal('codex', user_initiated=False, model=MODEL)


# ── the key's value ──────────────────────────────────────────────────────────

def _everything_written(world):
    """Every file under the test's own folder except the fake CLI's own notes."""
    return {p: p.read_bytes() for p in world.tmp.rglob('*')
            if p.is_file() and not p.name.startswith('call-')}


@pytest.mark.parametrize('line', [
    'KEY TOKEN',
    json.dumps({'type': 'error', 'message': 'Incorrect API key provided: KEY TOKEN (401)'}),
    json.dumps({'type': 'item.completed',
                'item': {'type': 'agent_message', 'text': 'x KEY x TOKEN x'}})])
@pytest.mark.parametrize('via', ['echo_key', 'err'])
def test_an_echoed_key_reaches_no_log_record_error_argv_or_file(world, capsys, monkeypatch, line, via):
    monkeypatch.setenv('FAKE_REAL_KEY', SECRET)
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {via: line}, {'exit': 1}])
    _handle, session = world.run()
    call, = world.calls()
    shown = capsys.readouterr()
    for hidden in (SECRET, call['env']['CODEX_API_KEY']):
        assert hidden not in json.dumps(call['argv']) + call['prompt']
        assert hidden not in repr({k: v for k, v in session.items() if k != 'proc'})
        assert hidden not in '\n'.join(world.logs) + repr(world.notices)
        assert hidden not in shown.out + shown.err
        assert hidden not in json.dumps(billing.status(), default=str)
        assert not [p for p, raw in _everything_written(world).items() if hidden.encode() in raw]


def test_a_key_run_never_goes_through_the_restart_shim(world, monkeypatch):
    from mc import state
    import mc.agent_runtime as ar
    monkeypatch.setitem(state.CONFIG, 'agent_survive_restart_enabled', True)
    world.enable()
    world.exhaust()
    seen = {}

    def spawn(cmd, **kw):
        seen.update(kw)
        raise FileNotFoundError('not started')
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)
    with pytest.raises(Exception):
        world.dispatch()
    assert seen['cfg']['agent_survive_restart_enabled'] is False
    assert state.CONFIG['agent_survive_restart_enabled'] is True
    assert world.ledger()['runs'] == {}, 'no process, nothing held'
    assert world.spent() == 0


# ── a limit that lands mid-turn ──────────────────────────────────────────────

LIMIT = {'out': {'type': 'turn.failed', 'error': {'message': USAGE_LIMIT['message']}}}


def _weekly_out_later(world):
    """The quota service says the week is out; nothing has asked it yet."""
    world.enable()
    world.snapshot = snapshot(100, allowed=False)


def test_a_limit_before_any_output_runs_the_turn_once_on_the_key(world):
    _weekly_out_later(world)
    world.plan([{'thread': 1}, LIMIT, {'fail': USAGE_LIMIT}, {'exit': 1}], OK)
    _handle, session = world.run()
    first, second = world.calls()
    assert 'CODEX_API_KEY' not in first['env'] and on_key(second)
    assert second['prompt'] == first['prompt']
    assert session['status'] != 'error'


def test_the_second_start_is_never_followed_by_a_third(world):
    _weekly_out_later(world)
    world.plan([{'thread': 1}, LIMIT, {'fail': USAGE_LIMIT}, {'exit': 1}])
    _handle, session = world.run()
    assert len(world.calls()) == 2
    assert session['status'] == 'error'


@pytest.mark.parametrize('did', [{'say': 'working'}, {'tool': 'rm x'}])
def test_a_limit_after_output_or_a_tool_call_is_not_replayed(world, did):
    _weekly_out_later(world)
    world.plan([{'thread': 1}, did, LIMIT, {'fail': USAGE_LIMIT}, {'exit': 1}], OK)
    handle, session = world.run()
    assert len(world.calls()) == 1
    assert session['status'] == 'error'
    assert 'ran out part-way' in text_of(session)
    from mc import codex_run_error
    assert codex_run_error.summary_override(session).startswith('Incomplete run.')
    assert '_limit_resume_exhaustion' not in session, 'two systems would continue one run'
    world.runtime.write_followup(handle, 'go on')
    world.wait(session)
    again = world.calls()[1]
    assert 'resume' in again['argv'] and on_key(again)


def test_with_the_feature_off_a_limit_ends_the_turn_as_today(world):
    world.snapshot = snapshot(100, allowed=False)
    world.plan([{'thread': 1}, LIMIT, {'fail': USAGE_LIMIT}, {'exit': 1}])
    _handle, session = world.run()
    assert len(world.calls()) == 1 and al.get('codex')
    assert '_codex_account_note' not in session


@pytest.mark.parametrize('text,kind', [
    ('unexpected status 401 Unauthorized: Incorrect API key provided', 'key_rejected'),
    ('Quota exceeded. Check your plan and billing details.', 'balance_empty'),
    ('unexpected status 429 Too Many Requests: {"code": "credit_balance_exhausted"}',
     'balance_empty')])
def test_a_rejected_key_or_empty_balance_halts_without_a_retry(world, text, kind):
    world.enable()
    world.exhaust()
    before = al.get('codex')
    world.plan([{'thread': 1}, {'out': {'type': 'turn.failed', 'error': {'message': text}}}, {'exit': 1}])
    world.run()
    assert len(world.calls()) == 1
    assert world.ledger()['halt']['kind'] == kind
    assert len(world.notices) == 1
    assert world.spent() == 0
    assert al.get('codex')['recorded_at'] == before['recorded_at'], 'not the subscription failing'


def test_an_ordinary_rate_limit_halts_nothing(world):
    world.enable()
    world.exhaust()
    text = 'unexpected status 429 Too Many Requests: {"code": "rate_limit_exceeded"}'
    assert billing.classify(text) == ''
    world.plan([{'thread': 1}, {'out': {'type': 'turn.failed', 'error': {'message': text}}},
                {'exit': 1}])
    world.run()
    assert world.ledger().get('halt') is None and world.notices == []
    assert isinstance(world.reserve(), budget.Reservation)


def test_a_conversation_the_key_cannot_read_starts_fresh_once(world):
    world.enable()
    bad = {'message': 'invalid_encrypted_content: could not be verified', 'codex_error_info': 'other'}
    world.plan(OK, [{'thread': 1}, {'out': {'type': 'turn.failed', 'error': bad}}, {'fail': bad},
                    {'exit': 1}], OK)
    handle, session = world.run()
    world.exhaust()
    world.runtime.write_followup(handle, 'go on')
    world.wait(session)
    calls = world.calls()
    assert len(calls) == 3
    assert 'resume' in calls[1]['argv'] and 'resume' not in calls[2]['argv']
    assert 'go on' in calls[2]['prompt']
    assert 'starts a new one' in text_of(session)


def test_any_other_error_on_the_key_stops(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'out': {'type': 'turn.failed', 'error': {'message': 'server had an error'}}},
                {'exit': 1}])
    _handle, session = world.run()
    assert len(world.calls()) == 1 and session['status'] == 'error'


def test_a_replay_that_fails_the_same_way_is_not_started_a_third_time(world):
    """The second start is the last one, whatever stops it."""
    _weekly_out_later(world)
    bad = {'message': 'invalid_encrypted_content: could not be verified', 'codex_error_info': 'other'}
    world.plan([{'thread': 1}, LIMIT, {'fail': USAGE_LIMIT}, {'exit': 1}],
               [{'thread': 1}, {'out': {'type': 'turn.failed', 'error': bad}}, {'fail': bad},
                {'exit': 1}], OK)
    _handle, session = world.run()
    assert len(world.calls()) == 2
    assert session['status'] == 'error'


def test_a_turn_waits_until_the_previous_one_of_the_chat_is_counted(world, monkeypatch):
    monkeypatch.setattr(billing, 'SETTLE_WAIT_S', 0.2)
    world.enable()
    world.exhaust()
    world.plan(OK)
    handle, session = world.run()
    earlier = billing._runs['mc-1']
    earlier.settled.clear()
    with pytest.raises(billing.KeyRefused) as e:
        world.dispatch(session)
    assert e.value.code == 'busy' and len(world.calls()) == 1
    threading.Timer(0.05, earlier.settled.set).start()
    world.run(session)
    assert len(world.calls()) == 2


def test_a_key_run_is_never_retried_on_codexs_unnamed_default_model(world):
    world.enable()
    world.exhaust()
    refused = f"The '{MODEL}' model is not supported when using Codex"
    world.plan([{'thread': 1}, {'out': {'type': 'turn.failed', 'error': {'message': refused}}},
                {'exit': 1}])
    handle, session = world.run()
    assert len(world.calls()) == 1
    session['_codex_model_refused'] = MODEL
    proc = SimpleNamespace(_mc_codex_turn=billing.Turn(MODEL, billing._runs['mc-1']))
    assert world.runtime.retry_without_model(handle, proc) is False
    assert len(world.calls()) == 1
    # The gate would refuse such a start too, but by then the chat has announced a
    # retry and later turns would keep asking for the unnamed model.
    assert not any('retrying this turn' in str(line) for line in session['log_lines'])
    assert not session.get('_codex_native_model')
    assert not session.get('_codex_retried_without_model')


# ── errors Codex recovers from ───────────────────────────────────────────────

RETRY_401 = {'out': {'type': 'error', 'message': (
    'Reconnecting... 2/5 (unexpected status 401 Unauthorized, url: https://x.test/v1/responses)')}}


@pytest.mark.parametrize('then', [
    [{'say': 'ok'}, {'usage': [1000, 0, 10]}, {'done': {}}],
    [{'say': 'ok'}, {'usage': [1000, 0, 10]}, {'exit': 1}],
    [{'usage': [1000, 0, 10]}, {'sleep': 4}, {'exit': 1}]],
    ids=['finished', 'failed later on something else', 'only usage was seen'])
def test_an_error_codex_recovers_from_halts_nothing(world, then):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, RETRY_401, *then])
    world.run()
    assert world.ledger().get('halt') is None and world.notices == []
    assert isinstance(world.reserve(), budget.Reservation)


def test_a_run_that_ends_on_that_error_halts_and_books_the_try_under_way(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, RETRY_401, {'exit': 1}])
    world.run()
    assert world.ledger()['halt']['kind'] == 'key_rejected'
    assert world.spent() == pytest.approx(0.84), 'the next try may have been accepted'


@pytest.mark.parametrize('how', ['stopped by the meter', 'interrupted by a person'])
def test_a_run_that_was_ended_from_outside_does_not_halt_on_a_passing_error(world, how):
    world.enable()
    held = world.reserve()
    run = meter.KeyRun(run_id=held.run_id, session_id='s', model=MODEL, row=prices.rates(MODEL),
                       reserve_usd=held.reserve_usd, baseline=meter.empty_baseline())
    turn = billing.Turn(MODEL, run)
    proc = SimpleNamespace(_mc_codex_turn=turn, pid=4321)
    billing.observe_line(proc, json.dumps({'type': 'thread.started', 'thread_id': 't'}))
    billing.observe_line(proc, json.dumps(RETRY_401['out']))
    session = {}
    if how.startswith('stopped'):
        run.stopped = 'cap'
    else:
        session['_interrupted_pid'] = 4321
    billing.reader_done(proc, 1, session)
    assert run.failure == '' and world.ledger().get('halt') is None
    assert meter.final_cost(run)[0] == held.reserve_usd


# ── an organization OpenAI does not let run Codex ────────────────────────────

# What api.openai.com answered (HTTP 400) before any model work.
ORG_BARRED = (
    '{ "error": { "code": "codex_byok_restricted_by_api_credit_promo", "message": "This '
    'organization cannot be used for Codex usage because it is enrolled in the monthly API '
    'Credits benefit with ChatGPT subscriptions. To enable Codex usage, an Organization Owner '
    'must cancel the benefit on https://platform.openai.com/settings/organization/billing/'
    'overview.", "param": null, "type": "invalid_request_error" } }')
ORG_EVENTS = [{'out': {'type': 'error', 'message': ORG_BARRED}},
              {'out': {'type': 'turn.failed', 'error': {'message': ORG_BARRED}}}]
ORG_FAILED = [{'thread': 1}, *ORG_EVENTS,
              {'fail': {'message': ORG_BARRED, 'codex_error_info': 'other'}}, {'exit': 1}]


@pytest.mark.parametrize('text', [
    ORG_BARRED,
    'unexpected status 400 Bad Request: {"code": "codex_byok_restricted_by_something_else"}',
    'This organization cannot be used for Codex usage.'],
    ids=['as received', 'a sibling code', 'the sentence alone'])
def test_an_organization_barred_from_codex_is_its_own_failure(text):
    assert billing.classify(text) == 'org_not_allowed'


def test_a_barred_organization_halts_once_books_nothing_and_stays_stopped(world):
    world.enable()
    world.exhaust()
    world.plan(ORG_FAILED, OK)
    _handle, session = world.run()
    halt = world.ledger()['halt']
    assert halt['kind'] == 'org_not_allowed'
    assert 'monthly API credits benefit' in halt['reason']
    assert len(world.notices) == 1
    assert world.spent() == 0 and world.ledger()['runs'] == {}
    assert 'Codex runs on the key are stopped' in text_of(session)
    with pytest.raises(billing.KeyRefused) as e:
        world.dispatch(session)
    assert e.value.code == 'halted_org_not_allowed'
    assert 'monthly API credits benefit' in str(e.value)
    assert len(world.calls()) == 1 and len(world.notices) == 1


def test_a_one_shot_of_a_barred_organization_halts_and_books_nothing(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, *ORG_EVENTS, {'exit': 1}])
    assert not world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert world.ledger()['halt']['kind'] == 'org_not_allowed'
    assert world.spent() == 0 and world.ledger()['runs'] == {}
    assert len(world.notices) == 1
    assert not world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert len(world.calls()) == 1 and len(world.notices) == 1


def test_requests_counted_before_the_organization_was_barred_stay_booked(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'working'}, {'usage': [10_000, 0, 100]}, *ORG_FAILED[1:]])
    world.run()
    assert world.ledger()['halt']['kind'] == 'org_not_allowed'
    assert world.spent() == pytest.approx(OK_USD)


# ── one-shots ────────────────────────────────────────────────────────────────

def test_a_one_shot_uses_the_same_gate_and_is_booked_from_its_own_report(world):
    world.enable()
    world.exhaust()
    usage = {'input_tokens': 4_000, 'cached_input_tokens': 0, 'output_tokens': 50}
    world.plan([{'thread': 1}, {'say': 'short'}, {'out': {'type': 'turn.completed', 'usage': usage}}])
    assert world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert world.spent() == pytest.approx((4_000 * 2.5 + 50 * 10) / 1e6)
    budget.save_settings({'cap_usd': 0.1}, confirmed=True)
    assert world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL) is None
    assert 'cap is reached' in world.runtime.last_error
    assert len(world.calls()) == 1


def test_a_one_shot_without_a_usage_report_books_the_whole_reserve(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'short'}])
    world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert world.spent() == pytest.approx(0.84)


def test_a_one_shot_on_the_subscription_goes_through_the_old_code(world):
    world.enable()
    world.plan([{'thread': 1}, {'say': 'short'}, {'out': {'type': 'turn.completed', 'usage': {}}}])
    world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    call, = world.calls()
    assert 'CODEX_API_KEY' not in call['env'] and 'model_context_window=272000' not in call['argv']


def test_a_one_shot_that_will_not_end_loses_the_key_and_keeps_its_hold(world, monkeypatch):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'sleep': 60}])
    monkeypatch.setattr(billing, 'ONESHOT_TIMEOUT_S', 1)
    real, tries = meter._kill, []

    def kill(pid):
        tries.append(pid)
        if len(tries) >= 3:
            real(pid)
    monkeypatch.setattr(meter, '_kill', kill)
    waited = subprocess.Popen.wait
    monkeypatch.setattr(subprocess.Popen, 'wait',
                        lambda self, timeout=None: waited(self, min(timeout or 1, 1)))
    lanes = []
    opened = relay.open_lane
    monkeypatch.setattr(relay, 'open_lane', lambda k: lanes.append(opened(k)) or lanes[-1])
    with pytest.raises(subprocess.TimeoutExpired):
        billing.oneshot([*world.runtime._cmd_prefix(), 'exec', '-m', MODEL], 'text',
                        cwd=str(world.project))
    assert lanes[0].closed and len(world.ledger()['runs']) == 1
    end = time.time() + 10
    while time.time() < end and world.ledger()['runs']:
        time.sleep(0.05)
    assert world.ledger()['runs'] == {} and len(tries) >= 3
    assert world.spent() == pytest.approx(0.84)


def test_a_one_shots_passing_error_halts_nothing(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, RETRY_401, {'say': 'short'}, {'exit': 1}])
    world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert world.ledger().get('halt') is None
    assert world.spent() == pytest.approx(0.84)


@pytest.mark.parametrize('last,usd', [
    (RETRY_401, 0.84),
    ({'out': {'type': 'turn.failed', 'error': {'message': '401 invalid_api_key'}}}, 0)],
    ids=['its next try may have been accepted', 'nothing was accepted'])
def test_a_one_shot_that_ends_on_a_rejected_key(world, last, usd):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, last, {'exit': 1}])
    world.runtime.oneshot(prompt='text', system_prompt='sys', model=MODEL)
    assert world.ledger()['halt']['kind'] == 'key_rejected'
    assert world.spent() == pytest.approx(usd)
