"""An idle Claude's percentage comes from the CLI's own `/usage` command."""
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from mc import claude_live_usage as live, claude_usage_source as source

NOW = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
TEXT = ('You are currently using your subscription to power your Claude Code usage\n\n'
        'Current week (all models): {pct}% used · day 5 of 7 · resets {reset}\n'
        'Current week (Fable): 0% used · resets Dec 24, 6pm (UTC)\n')


@pytest.fixture(autouse=True)
def no_readings(monkeypatch):
    monkeypatch.setattr(source, '_STREAM_WINDOWS', {})


def _answer(pct=30, turns=0):
    reset = datetime.now(timezone.utc) + timedelta(days=2)
    stamp = f"{reset:%b} {reset.day}, {reset.hour % 12 or 12}{'pm' if reset.hour > 11 else 'am'} (UTC)"
    return {'num_turns': turns, 'result': TEXT.format(pct=pct, reset=stamp)}


def _count(monkeypatch, answer):
    calls = []

    def run():
        calls.append(1)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(live, '_run_usage_command', run)
    return calls


def _finish(thread):
    assert thread is not None
    thread.join(5)
    assert not thread.is_alive()


@pytest.mark.parametrize('reset, expected', [
    ('Dec 24, 6pm (UTC)', datetime(2026, 12, 24, 18, tzinfo=timezone.utc)),
    ('Dec 24 at 6:30am (UTC)', datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc)),
    ('Jan 2, 12am (UTC)', datetime(2027, 1, 2, tzinfo=timezone.utc)),
    ('12pm (UTC)', datetime(2026, 12, 23, 12, tzinfo=timezone.utc)),
    ('12am (UTC)', datetime(2026, 12, 24, tzinfo=timezone.utc)),
])
def test_reads_the_all_models_week(reset, expected):
    assert live.parse_week(TEXT.format(pct=30, reset=reset), NOW) == (30.0, expected.timestamp())


def test_text_without_a_weekly_line_is_no_reading():
    assert live.parse_week('You are using an API key', NOW) is None


def test_a_reading_is_stored_and_not_asked_for_again(monkeypatch):
    calls = _count(monkeypatch, _answer(30))
    _finish(live.refresh_if_stale())
    week = (source.read_usage_limits() or {})['seven_day']
    assert (week['utilization'], week['source']) == (30, 'claude_usage_command')
    assert live.refresh_if_stale() is None
    _finish(live.refresh_if_stale(force=True))
    assert len(calls) == 2


def test_a_recent_chat_reading_needs_no_command(monkeypatch):
    calls = _count(monkeypatch, _answer())
    source.observe_usage_command(29, (datetime.now(timezone.utc) + timedelta(days=2)).timestamp())
    assert live.refresh_if_stale() is None
    assert calls == []


def test_a_failure_is_retried_sooner_and_backs_off(monkeypatch):
    now = 1_000_000.0
    monkeypatch.setattr(live.time, 'time', lambda: now)
    calls = _count(monkeypatch, subprocess.TimeoutExpired('claude', 60))
    for wait in (2, 4, 8, 10, 10):
        _finish(live.refresh_if_stale())
        now += wait * 60 - 1
        assert live.refresh_if_stale() is None
        now += 1
    assert len(calls) == 5


def test_a_success_after_failures_restores_the_normal_wait(monkeypatch):
    _count(monkeypatch, OSError('gone'))
    _finish(live.refresh_if_stale())
    _count(monkeypatch, _answer())
    _finish(live.refresh_if_stale(force=True))
    assert live._wait_s() == live.STALE_AFTER_S


def test_an_answer_that_spent_a_turn_stops_all_further_runs(monkeypatch):
    calls = _count(monkeypatch, _answer(turns=1))
    _finish(live.refresh_if_stale())
    assert source.read_usage_limits() is None
    assert live.refresh_if_stale(force=True) is None
    assert len(calls) == 1


def test_the_pod_document_source_never_starts_the_cli(monkeypatch):
    calls = _count(monkeypatch, _answer())
    monkeypatch.setitem(live.state.CONFIG, 'claude_usage_source', 'runner')
    assert live.refresh_if_stale(force=True) is None
    assert calls == []
