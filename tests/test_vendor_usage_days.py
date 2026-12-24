"""OpenAI's daily Codex totals beside Clayrune's own (dac7c0e5,
mc/vendor_usage_days.py). Nothing here starts codex."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from mc import allowance_probe, human_only_gate, run_ledger_store, vendor_usage_days as vd
from mc.blueprints import run_ledger_routes
from mc.usage_breakdown_store import UsageBreakdownStore, db_path_for

NOW = datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc)
M = 1_000_000


@pytest.fixture
def store(tmp_path):
    return UsageBreakdownStore(db_path_for(tmp_path))


def answer(monkeypatch, days, why=''):
    calls = []
    monkeypatch.setattr(vd, '_read_account_usage', lambda: (calls.append(1), (days, why))[1])
    return calls


def checkpoint(store, sid, kind, at, total):
    store.record_session_checkpoint(
        session_id=sid, provider='codex', checkpoint_type=kind, observed_at=at, input_fresh=None,
        input_cache_write=None, input_cache_read=None, input_processed_total=total,
        output_tokens=None if total is None else 0, output_reasoning=None, token_coverage='complete')


def fact(store, sid, total, ended_at):
    store.upsert_session_fact(sid, {'provider': 'codex', 'status': 'completed', 'started_at': ended_at,
                                    'ended_at': ended_at, 'input_processed_total': total,
                                    'output_tokens': None if total is None else 0})


def run(store, run_id, *, at='2026-12-23T10:00:00+00:00', tokens=None, **fields):
    row = {'run_id': run_id, 'kind': 'text', 'feature': 'x', 'provider': 'codex', 'started_at': at,
           'ended_at': at, 'status': 'ok', 'tokens_in': tokens, **fields}
    with store._connection(write=True) as db:
        run_ledger_store.insert_run(db, row)


def day(out, name):
    return next(d for d in out['days'] if d['day'] == name)


# ── the read ─────────────────────────────────────────────────────────────────

def test_parse_result_keeps_only_whole_buckets():
    assert vd.parse_result({'dailyUsageBuckets': [
        {'startDate': '2026-12-22', 'tokens': 5}, {'startDate': 'soon', 'tokens': 1},
        {'startDate': '2026-12-23'}, None]}) == {'2026-12-22': 5}
    assert vd.parse_result({}) is None
    assert vd.parse_result(None) is None


def test_the_default_reader_starts_nothing_under_tests(monkeypatch):
    monkeypatch.setattr(allowance_probe.subprocess, 'Popen', lambda *a, **k: pytest.fail('spawned'))
    assert vd._read_account_usage() == (None, 'Codex is not read under tests.')


def test_reads_at_most_once_an_hour_and_keeps_the_newest(store, monkeypatch):
    calls = answer(monkeypatch, {'2026-12-23': 5})
    assert vd.refresh(store, now=NOW)
    assert not vd.refresh(store, now=NOW + timedelta(minutes=59))
    assert len(calls) == 1
    calls = answer(monkeypatch, {'2026-12-23': 9})
    assert vd.refresh(store, now=NOW + timedelta(minutes=60))
    with store._connection(write=False) as db:
        assert [tuple(r) for r in db.execute('SELECT day, tokens FROM vendor_usage_day')] == [('2026-12-23', 9)]


def test_a_failed_read_counts_toward_the_hour_and_is_reported_without_zeros(store, monkeypatch):
    calls = answer(monkeypatch, None, 'Codex is not installed.')
    assert not vd.refresh(store, now=NOW)
    assert not vd.refresh(store, now=NOW + timedelta(minutes=5))
    assert len(calls) == 1
    out = vd.comparison(store, now=NOW)
    assert (out['error'], out['read_at'], out['days']) == ('Codex is not installed.', None, [])


def test_refresh_never_raises(store, monkeypatch):
    def boom():
        raise OSError('nope')
    monkeypatch.setattr(vd, '_read_account_usage', boom)
    assert vd.refresh(store, now=NOW) is False
    assert vd.comparison(store, now=NOW)['error'] == 'The Codex read failed.'
    assert vd.refresh(object(), now=NOW) is False


def test_a_later_failure_keeps_the_stored_days(store, monkeypatch):
    answer(monkeypatch, {'2026-12-23': 9})
    vd.refresh(store, now=NOW)
    answer(monkeypatch, None, 'Codex did not answer.')
    vd.refresh(store, now=NOW + timedelta(hours=2))
    out = vd.comparison(store, now=NOW)
    assert out['error'] == 'Codex did not answer.' and out['read_at'] == NOW.isoformat()
    assert day(out, '2026-12-23')['vendor'] == 9


def test_app_server_call_sends_the_method_it_was_given(monkeypatch):
    import io
    import json
    sent = []

    class Proc:
        pid = 0
        stdin = type('In', (), {'write': lambda s, t: sent.append(json.loads(t)), 'flush': lambda s: None,
                                'close': lambda s: None})()
        stdout = io.StringIO('{"id":1,"result":{}}\n{"id":2,"result":{"dailyUsageBuckets":[]}}\n')

    monkeypatch.setattr(allowance_probe.subprocess, 'Popen', lambda *a, **k: Proc())
    monkeypatch.setattr(allowance_probe, '_tree_kill', lambda p: None)
    reply = allowance_probe.codex_app_server_call(['codex'], 'account/usage/read')
    assert reply['result'] == {'dailyUsageBuckets': []}
    assert [m['method'] for m in sent] == ['initialize', 'initialized', 'account/usage/read']


# ── what Clayrune recorded ───────────────────────────────────────────────────

def test_a_chat_over_two_days_is_split_by_the_rise_of_its_counter(store):
    checkpoint(store, 'a', 'baseline', '2026-12-22T23:00:00+00:00', 0)
    checkpoint(store, 'a', 'sample_tick', '2026-12-22T23:50:00+00:00', 30 * M)
    checkpoint(store, 'a', 'sample_tick', '2026-12-22T23:55:00+00:00', None)     # unreadable tick
    checkpoint(store, 'a', 'completion', '2026-12-23T00:10:00+00:00', 100 * M)
    fact(store, 'a', 100 * M, '2026-12-23T00:10:00+00:00')
    ours = vd.recorded_by_day(store, since_day='2026-12-10', include_incognito=True)
    assert (ours['2026-12-22']['chats'], ours['2026-12-23']['chats']) == (30 * M, 70 * M)


def test_a_counter_that_falls_started_again(store):
    checkpoint(store, 'a', 'completion', '2026-12-23T01:00:00+00:00', 50 * M)
    checkpoint(store, 'a', 'completion', '2026-12-23T02:00:00+00:00', 7 * M)
    fact(store, 'a', 7 * M, '2026-12-23T02:00:00+00:00')
    assert vd.recorded_by_day(store, since_day='2026-12-10', include_incognito=True)['2026-12-23']['chats'] == 57 * M


def test_a_fact_without_or_ahead_of_checkpoints_is_counted_once(store):
    fact(store, 'only-fact', 4 * M, '2026-12-23T01:00:00+00:00')
    checkpoint(store, 'b', 'completion', '2026-12-23T01:00:00+00:00', 2 * M)
    fact(store, 'b', 5 * M, '2026-12-23T03:00:00+00:00')
    assert vd.recorded_by_day(store, since_day='2026-12-10', include_incognito=True)['2026-12-23']['chats'] == 9 * M


def test_the_ledger_adds_only_what_the_history_does_not_hold(store):
    fact(store, 'a', 10 * M, '2026-12-23T01:00:00+00:00')
    run(store, 'same-chat', kind='chat', session_id='a', tokens=10 * M)
    run(store, 'unsaved-chat', kind='chat', session_id='z', tokens=3 * M)
    run(store, 'text', tokens=2 * M, tokens_out=1 * M)
    run(store, 'private', kind='chat', incognito=1, tokens=4 * M)
    run(store, 'no-figure')
    run(store, 'never-started', status='not_started')
    run(store, 'claude', provider='claude', tokens=99 * M)
    run(store, 'version', uses_model=0)
    got = vd.recorded_by_day(store, since_day='2026-12-10', include_incognito=True)['2026-12-23']
    assert got == {'chats': 10 * M, 'other': 10 * M, 'without_tokens': 1}
    got = vd.recorded_by_day(store, since_day='2026-12-10', include_incognito=False)['2026-12-23']
    assert got['other'] == 6 * M


# ── the comparison ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('vendor,ours,state', [
    (1000 * M, 970 * M, 'match'),          # the 3% of the calibration days
    (1000 * M, 100 * M, 'gap'),
    (4 * M, 0, 'match'),                   # small
    (20 * M, 0, 'gap'),
    (200 * M, 700 * M, 'more_recorded'),
    (None, 3 * M, 'no_figure'),
])
def test_states(vendor, ours, state):
    assert vd._state(vendor, ours) == state


def test_comparison_covers_14_days_and_marks_today(store, monkeypatch):
    answer(monkeypatch, {'2026-12-22': 404 * M, '2026-12-23': 1006 * M})
    vd.refresh(store, now=NOW)
    fact(store, 'a', 64 * M, '2026-12-23T01:00:00+00:00')
    out = vd.comparison(store, now=NOW)
    assert [d['day'] for d in out['days']][::13] == ['2026-12-23', '2026-12-10']
    today = day(out, '2026-12-23')
    assert (today['difference'], today['state'], today['provisional']) == (942 * M, 'gap', True)
    quiet = day(out, '2026-12-20')
    assert (quiet['vendor'], quiet['difference'], quiet['state']) == (None, None, 'no_figure')
    assert out['label'] == 'Not started by Clayrune, or not recorded'


def test_route_carries_the_days(tmp_path, store, monkeypatch):
    answer(monkeypatch, {datetime.now(timezone.utc).date().isoformat(): 5})
    vd.refresh(store)
    monkeypatch.setattr(human_only_gate, 'is_human_reader', lambda: True)
    app = Flask(__name__)
    app.register_blueprint(run_ledger_routes.create_blueprint(tmp_path))
    body = app.test_client().get('/api/system/usage/background').get_json()
    assert len(body['vendor_days']['days']) == 14 and body['vendor_days']['days'][0]['vendor'] == 5


def test_a_v8_database_gains_the_two_tables_and_keeps_its_rows(store):
    run(store, 'kept', tokens=1)
    with sqlite3.connect(store.db_path) as raw:
        raw.execute('DROP TABLE vendor_usage_day')
        raw.execute('DROP TABLE vendor_usage_read')
        raw.execute('PRAGMA user_version=8')
    with store._connection(write=False) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 9
        assert [r['run_id'] for r in run_ledger_store.list_runs(db)] == ['kept']
        assert vd._rows.read_state(db, 'codex') is None
