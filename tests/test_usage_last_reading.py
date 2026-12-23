"""The Claude bar falls back to the last stored reading, for display only."""
from datetime import datetime, timedelta, timezone

import pytest

from mc import provider_allowance, usage_last_reading as ulr
from mc.usage_breakdown_store import UsageBreakdownStore, db_path_for


@pytest.fixture
def store(tmp_path):
    return UsageBreakdownStore(db_path_for(tmp_path))


def _record(store, pct, observed, resets, scope='all'):
    store.record_allowance_sample(
        provider='claude', window_kind='7d', window_scope=scope, raw_utilization=pct,
        resets_at=resets.isoformat(), source_observed_at=observed.isoformat(),
        source_version='claude_stream')


def test_newest_reading_of_the_open_window_is_returned_as_stale(store):
    now = datetime.now(timezone.utc)
    _record(store, 20.0, now - timedelta(hours=3), now + timedelta(days=2))
    _record(store, 21.0, now - timedelta(hours=2), now + timedelta(days=2))
    _record(store, 90.0, now - timedelta(hours=1), now + timedelta(days=2), scope='opus')
    got = ulr.last_claude_weekly(store)
    assert got is not None
    assert (got['utilization'], got['stale']) == (21.0, True)
    assert got['sampled_at'] == (now - timedelta(hours=2)).isoformat()


def test_a_window_that_has_reset_shows_nothing(store):
    now = datetime.now(timezone.utc)
    _record(store, 80.0, now - timedelta(hours=2), now - timedelta(minutes=1))
    assert ulr.last_claude_weekly(store) is None


def test_a_fresh_reading_is_never_replaced(store):
    now = datetime.now(timezone.utc)
    _record(store, 21.0, now - timedelta(hours=2), now + timedelta(days=2))
    weekly = {'claude': {'utilization': 29.0}}
    ulr.fill_missing_claude(weekly, store)
    assert weekly == {'claude': {'utilization': 29.0}}


def test_an_unreadable_store_leaves_the_other_bars(store, monkeypatch):
    def broken(**kwargs):
        raise OSError('locked')
    monkeypatch.setattr(store, 'list_allowance_samples', broken)
    weekly = {'codex': {'utilization': 24}}
    ulr.fill_missing_claude(weekly, store)
    assert weekly == {'codex': {'utilization': 24}}


def test_usage_route_shows_it_and_engine_choice_does_not(store, monkeypatch):
    from flask import Flask
    from mc.blueprints import system_routes as sr
    now = datetime.now(timezone.utc)
    _record(store, 21.0, now - timedelta(hours=2), now + timedelta(days=2))
    monkeypatch.setattr(sr, '_usage_breakdown_store', lambda: store)
    monkeypatch.setattr(sr, '_read_claude_usage_limits', lambda **k: None)
    monkeypatch.setattr(sr, '_fetch_codex_weekly_usage', lambda: {'utilization': 24})
    monkeypatch.setattr(sr, '_fetch_codex_usage_detail', lambda: None)
    monkeypatch.setattr(sr, '_mc_usage_from_agent_logs', lambda: {})
    with Flask(__name__).test_request_context():
        body = sr.system_usage_get().get_json()
    assert list(body['provider_weekly_usage']) == ['claude', 'codex']
    assert body['provider_weekly_usage']['claude']['stale'] is True
    assert body['usage_limits'] is None
    providers = [{'name': 'claude'}]
    provider_allowance.attach_to_providers(providers)
    assert providers[0]['allowance']['used_percent'] is None
