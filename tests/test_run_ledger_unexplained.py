"""Vendor meter rises no recorded run explains, and the report route (dac7c0e5)."""
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from mc import human_only_gate, run_ledger_report, run_ledger_store, run_ledger_unexplained as un
from mc.blueprints import run_ledger_routes
from mc.usage_breakdown_store import UsageBreakdownStore, db_path_for

RESET = '2026-12-29T00:00:00+00:00'


def t(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def reading(at, points, resets=RESET):
    return {'at': t(at).isoformat(), 'utilization': points, 'resets_at': resets}


# The real shape of 2026-12-22/23: a measured pace first, then 875 minutes in
# which only the last 4 are covered, by the run that produced the reading.
GAP = [reading('2026-12-22T00:00', 30), reading('2026-12-22T01:00', 36),
       reading('2026-12-22T02:30', 36), reading('2026-12-23T17:04', 80)]
SPANS = [(t('2026-12-22T00:00'), t('2026-12-22T01:00')), (t('2026-12-23T17:00'), t('2026-12-23T17:04'))]


def test_the_codex_gap_is_found_with_its_size_and_interval():
    [row] = un.find(GAP, SPANS)
    assert (row['from_points'], row['to_points']) == (36, 80)
    assert row['started_at'].startswith('2026-12-22T0') and row['ended_at'].startswith('2026-12-23T17:04')
    assert 40 < row['unexplained_points'] < 44
    assert row['label'] == 'Not started by Clayrune, or not recorded'


def test_recorded_work_at_a_known_pace_is_explained():
    rows = [reading('2026-12-22T00:00', 0), reading('2026-12-22T01:00', 10), reading('2026-12-22T02:00', 20)]
    assert un.find(rows, [(t('2026-12-22T00:00'), t('2026-12-22T02:00'))]) == []


def test_a_window_reset_is_not_a_rise():
    rows = [reading('2026-12-22T00:00', 90), reading('2026-12-22T05:00', 4, '2027-01-05T00:00:00+00:00')]
    assert un.find(rows, []) == []


def test_a_slow_leak_in_one_point_steps_is_still_found():
    rows = [reading(f'2026-12-22T{h:02}:00', h) for h in range(8)]
    [row] = un.find(rows, [])
    assert row['unexplained_points'] == 7


@pytest.fixture
def client(tmp_path, monkeypatch):
    store = UsageBreakdownStore(db_path_for(tmp_path))
    start = datetime.now(timezone.utc) - timedelta(hours=20)
    with store._connection(write=True) as db:
        for hours, points in ((0, 36), (14, 80)):
            run_ledger_store.note_meter(db, provider='codex', window_kind='7d', utilization=points,
                                        resets_at=None, seen_at=(start + timedelta(hours=hours)).isoformat())
        base = {'provider': 'claude', 'kind': 'text', 'started_at': start.isoformat(),
                'ended_at': start.isoformat(), 'status': 'ok'}
        run_ledger_store.insert_run(db, {**base, 'run_id': 'a', 'feature': 'mc.memory._condense_plan',
                                         'tokens_in': 1200, 'tokens_out': 40})
        run_ledger_store.insert_run(db, {**base, 'run_id': 'b', 'feature': 'mc.memory._condense_plan'})
        run_ledger_store.insert_run(db, {**base, 'run_id': 'c', 'feature': 'chat', 'kind': 'chat'})
        run_ledger_store.insert_run(db, {**base, 'run_id': 'd', 'feature': 'x', 'incognito': 1})
    run_ledger_report._cache.clear()
    app = Flask(__name__)
    app.register_blueprint(run_ledger_routes.create_blueprint(tmp_path))
    human = {'yes': True}
    monkeypatch.setattr(human_only_gate, 'is_human_reader', lambda: human['yes'])
    c = app.test_client()
    c.human = human  # type: ignore[attr-defined]
    return c


def test_report_route(client):
    body = client.get('/api/system/usage/background?days=7').get_json()
    [gap] = body['unexplained']
    assert (gap['provider'], gap['unexplained_points']) == ('codex', 44)
    groups = {g['feature']: g for g in body['groups']}
    assert set(groups) == {'Memory: shorten the index', 'Incognito run'}      # an open chat is not background
    memory = groups['Memory: shorten the index']
    assert (memory['calls'], memory['tokens_in'], memory['tokens_unknown']) == (2, 1200, 1)


def test_an_agent_is_not_told_about_incognito_runs(client):
    client.human['yes'] = False
    assert 'ncognito run' not in client.get('/api/system/usage/background').get_data(as_text=True)


def test_codex_probe_reading_is_stored_once_while_flat(tmp_path):
    store = UsageBreakdownStore(tmp_path / 'u.sqlite')
    for minute in (0, 5):
        run_ledger_report.note_codex_probe(store, {
            'source': 'probe', 'sampled_at': f'2026-12-23T10:0{minute}:00+00:00',
            'five_hour': None, 'weekly': {'utilization': 80.0, 'resets_at': RESET}})
    with store._connection(write=False) as db:
        [row] = run_ledger_store.list_meter(db, provider='codex', window_kind='7d')
    assert (row['utilization'], row['last_seen_at'][:16]) == (80.0, '2026-12-23T10:05')
