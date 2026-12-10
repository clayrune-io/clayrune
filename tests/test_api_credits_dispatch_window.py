"""Ron's 2026-12-09 ruling: credits are for scheduled runs; an agent-dispatched
session stays on the subscription until the last `dispatch_window_days` of the
credit cycle. Clock pinned per test; reset day 1, so the cycle ends Dec 1 -> Jan 1.
"""
from datetime import datetime, timezone

import pytest

from test_api_credits_session import isolated, session  # noqa: F401  (isolated is a pytest fixture)
from mc import api_credits_budget as budget
from mc import api_credits_session as billing

DISPATCH = ['dispatch', 'workflow', 'hivemind_orchestrator', 'hivemind_worker']
SCHEDULED = ['schedule', 'steward', 'night_review', 'night-review']


def at(monkeypatch, month, day, **settings):
    monkeypatch.setattr(budget, '_now_fn', lambda: datetime(2026, month, day, tzinfo=timezone.utc))
    budget.save_settings({**budget.load_settings(), 'reset_day': 1, **settings})


@pytest.mark.parametrize('trigger', SCHEDULED)
@pytest.mark.parametrize('month,day', [(12, 1), (12, 15), (12, 31)])
def test_scheduled_always_eligible(trigger, month, day, monkeypatch):
    at(monkeypatch, month, day)
    assert billing.eligible(session(trigger_type=trigger))
    assert billing.would_bill_credits(trigger, None, None, 'claude-haiku-5-5')


@pytest.mark.parametrize('trigger', DISPATCH)
def test_dispatch_day_one_is_not_eligible(trigger, monkeypatch):
    at(monkeypatch, 12, 1)
    s = session(trigger_type=trigger)
    assert not billing.eligible(s)
    assert not billing.would_bill_credits(trigger, None, None, 'claude-haiku-5-5')
    env = billing.env_for_session(s, {})
    assert 'ANTHROPIC_API_KEY' not in env
    assert (s['billing'], s['billing_reason']) == ('subscription', 'dispatch_outside_window')


@pytest.mark.parametrize('trigger', DISPATCH)
def test_dispatch_three_days_before_cycle_end_is_eligible(trigger, monkeypatch, isolated):
    at(monkeypatch, 12, 29)          # Dec 29 -> Jan 1 is 3 days left
    s = session(trigger_type=trigger)
    assert billing.eligible(s)
    assert billing.would_bill_credits(trigger, None, None, 'claude-haiku-5-5')
    assert billing.env_for_session(s, {})['ANTHROPIC_API_KEY'] == 'unit-test-key'
    assert s['billing'] == 'credits'


@pytest.mark.parametrize('month,day,expected', [
    (12, 24, False),                 # 8 days left
    (12, 25, True),                  # 7 days left: the window's first day
    (12, 31, True)])                 # 1 day left
def test_window_edge(month, day, expected, monkeypatch):
    at(monkeypatch, month, day)
    assert billing.eligible(session(trigger_type='dispatch')) is expected


def test_window_follows_the_reset_day_not_the_calendar_month(monkeypatch):
    at(monkeypatch, 12, 10, reset_day=15)       # Dec 10 -> Dec 15: 5 days left
    assert billing.eligible(session(trigger_type='dispatch'))
    at(monkeypatch, 12, 16, reset_day=15)       # new cycle: 30 days left
    assert not billing.eligible(session(trigger_type='dispatch'))


def test_window_zero_never_opens(monkeypatch):
    at(monkeypatch, 12, 31, dispatch_window_days=0)
    assert not billing.eligible(session(trigger_type='dispatch'))
    assert not billing.would_bill_credits('dispatch', None, None, 'claude-haiku-5-5')
    assert billing.eligible(session(trigger_type='schedule'))


def test_window_31_is_always_open(monkeypatch):
    at(monkeypatch, 12, 1, dispatch_window_days=31)
    assert billing.eligible(session(trigger_type='dispatch'))


@pytest.mark.parametrize('trigger', ['manual', 'manual-with-spawner'])
def test_manual_never_eligible(trigger, monkeypatch):
    at(monkeypatch, 12, 31, dispatch_window_days=31)
    extra = {'_notify_session': 'parent'} if trigger != 'manual' else {}
    assert not billing.eligible(session(trigger_type='manual', **extra))


def test_spawner_only_session_follows_the_window(monkeypatch):
    at(monkeypatch, 12, 1)
    s = session(trigger_type='', _notify_session='parent')
    assert not billing.eligible(s)
    assert not billing.would_bill_credits('', None, 'parent', 'claude-haiku-5-5')
    at(monkeypatch, 12, 30)
    assert billing.eligible(s)
    assert billing.would_bill_credits('', None, 'parent', 'claude-haiku-5-5')


def test_both_checks_agree_over_the_whole_cycle(monkeypatch):
    for day in range(1, 32):
        at(monkeypatch, 12, day)
        for trigger in DISPATCH + SCHEDULED:
            assert (billing.eligible(session(trigger_type=trigger))
                    == billing.would_bill_credits(trigger, None, None, 'claude-haiku-5-5')), (day, trigger)


def test_sticky_subscription_survives_the_window_opening(monkeypatch):
    at(monkeypatch, 12, 1)
    s = session(trigger_type='dispatch')
    billing.env_for_session(s, {})
    assert s['billing'] == 'subscription'
    at(monkeypatch, 12, 30)
    assert 'ANTHROPIC_API_KEY' not in billing.env_for_session(s, {})
    assert s['billing'] == 'subscription'
    assert not billing.would_bill_credits('dispatch', None, None, 'claude-haiku-5-5',
                                          billing='subscription')


def test_sticky_credits_survives_the_window_closing(monkeypatch):
    at(monkeypatch, 12, 30)
    s = session(trigger_type='dispatch')
    assert billing.env_for_session(s, {})['ANTHROPIC_API_KEY'] == 'unit-test-key'
    monkeypatch.setattr(budget, '_now_fn', lambda: datetime(2027, 1, 2, tzinfo=timezone.utc))  # fresh cycle, window closed
    assert not billing.eligible(session(trigger_type='dispatch'))
    assert billing.env_for_session(s, {})['ANTHROPIC_API_KEY'] == 'unit-test-key'
    assert billing.would_bill_credits('dispatch', None, None, 'claude-haiku-5-5', billing='credits')


# ── the setting ───────────────────────────────────────────────────────────────

def test_default_is_seven_days():
    assert budget.default_settings()['dispatch_window_days'] == 7
    assert budget.clean_settings({})['dispatch_window_days'] == 7


@pytest.mark.parametrize('value', [0, 1, 7, 31])
def test_valid_values_validate(value):
    s, problem = budget.validate_settings({'dispatch_window_days': value})
    assert s is not None and problem == '' and s['dispatch_window_days'] == value


@pytest.mark.parametrize('value', [-1, 32, 7.5, 'seven', True])
def test_invalid_values_are_rejected(value):
    assert budget.validate_settings({'dispatch_window_days': value})[0] is None


def test_unreadable_stored_value_falls_back_to_default():
    assert budget.clean_settings({'dispatch_window_days': 99})['dispatch_window_days'] == 7
    assert budget.clean_settings({'dispatch_window_days': 2.5})['dispatch_window_days'] == 7


def test_widening_the_window_needs_the_passcode_narrowing_does_not():
    from mc.blueprints import api_credits_routes as routes
    old = {**budget.default_settings(), 'mode': 'on', 'dispatch_window_days': 7}
    assert routes._widens_spend(old, {**old, 'dispatch_window_days': 14})
    assert not routes._widens_spend(old, {**old, 'dispatch_window_days': 3})
    assert not routes._widens_spend(old, {**old, 'dispatch_window_days': 0})
