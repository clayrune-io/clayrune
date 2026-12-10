"""Booking follows the env the running process was spawned with.

A Mode B child cannot change its auth after spawn. When the stop point (or a
vault/gate failure) flips session['billing'] to 'subscription' mid-turn, the
child still calls the API with the key it was given, and the API still bills
it. record_result used to read the session's current field, returned early,
and the turn never reached the ledger. The reader now pins the billing its
spawn env carried (proc_cost) and books from that.
"""
import io
import json
from unittest.mock import MagicMock

import pytest

import server  # noqa: F401  first import re-wires budget's data dir; do it before the fixtures do
from test_api_credits_session import isolated, session, event  # noqa: F401  (isolated is a pytest fixture)
from test_api_credits_unfinished_turn import assistant, result, spent, table_cost
from mc import api_credits_budget as budget
from mc import api_credits_session as billing


def spawn(s, env=None):
    """env_for_session + the reader's bind, as a real spawn does them."""
    counters: dict = {}
    child = billing.env_for_session(s, env or {})
    billing.bind_spawn(s, counters)
    return child, counters


def test_credits_child_is_booked_after_the_session_flips_to_subscription():
    s = session(billing='credits')
    child, counters = spawn(s)
    assert child['ANTHROPIC_API_KEY'] == 'unit-test-key'
    s.update(billing='subscription', billing_reason='stop_point_reached')   # the stop point lands mid-turn
    billing.record_result(s, event(.25), counters)
    assert spent() == pytest.approx(.25)


def test_subscription_child_is_not_booked_even_if_the_field_says_credits():
    s = session(billing='subscription')
    child, counters = spawn(s)
    assert 'ANTHROPIC_API_KEY' not in child
    s['billing'] = 'credits'
    billing.record_result(s, event(.25), counters)
    assert spent() == 0


def test_dispatch_outside_the_window_is_pinned_to_subscription(monkeypatch):
    s = session(trigger_type='dispatch')
    _child, counters = spawn(s)
    assert counters[billing._PROC] == 'subscription'
    billing.record_result(s, event(.25), counters)
    assert spent() == 0


def test_marker_is_what_this_call_returned_not_a_guess():
    s = session()
    spawn(s)                                   # a credits spawn leaves its marker consumed
    s2 = session(billing='subscription')
    billing.env_for_session(s2, {})
    assert s2[billing._SPAWN] == 'subscription'
    billing.env_for_session(s, {})
    assert s[billing._SPAWN] == 'credits'


def test_bind_consumes_the_marker_and_keeps_an_adopted_value():
    s = session()
    billing.env_for_session(s, {})
    counters: dict = {}
    billing.bind_spawn(s, counters)
    assert counters[billing._PROC] == 'credits' and billing._SPAWN not in s
    s[billing._SPAWN] = 'subscription'
    billing.bind_spawn(s, counters)            # an adopted process already holds its value
    assert counters[billing._PROC] == 'credits'


def test_without_a_marker_the_session_field_decides_as_before():
    s = session(billing='credits')
    billing.record_result(s, event(.25), {})
    assert spent() == pytest.approx(.25)
    s2 = session(billing='subscription')
    billing.record_result(s2, event(.5), {})
    assert spent() == pytest.approx(.25)


def test_in_flight_turn_of_a_credits_child_is_settled_after_the_flip():
    s = session(billing='credits')
    _child, counters = spawn(s)
    s.update(billing='subscription', billing_reason='stop_point_reached')
    tokens = (16, 12802, 1_595_064, 233_798)
    billing.note_assistant(s, counters, assistant('m1', tokens))
    assert billing.settle_unfinished(s, counters) == pytest.approx(table_cost(tokens))
    assert spent() == pytest.approx(table_cost(tokens))


def test_billing_error_handling_still_needs_the_session_on_credits():
    s = session(billing='credits')
    _child, counters = spawn(s)
    s['billing'] = 'subscription'
    text = 'Credit balance is too low'
    assert not billing.record_result(s, event(0, is_error=True, result=text), counters)
    assert budget.status()['state'] != 'stopped'


@pytest.mark.parametrize('reader_name', ['_read_agent_stream', '_read_agent_stream_b'])
def test_real_reader_books_a_credits_child_whose_session_already_flipped(reader_name, isolated,
                                                                         tmp_data_dir, monkeypatch):
    from mc.blueprints import agent_routes as routes
    tokens = (6, 925, 318_107, 133_564)
    proc = MagicMock(pid=-1)
    proc.stdout = io.StringIO(json.dumps(assistant('m1', tokens)) + '\n'
                              + json.dumps(result(table_cost(tokens), tokens)) + '\n')
    proc.wait.return_value = 0
    s = session(billing='credits', proc=proc, status='running', log_lines=[])
    billing.env_for_session(s, {})                 # the spawn: child gets the key
    s.update(billing='subscription', billing_reason='stop_point_reached')   # flips before the reader reports
    for name in ('_log_agent_completion', '_apply_mc_tool_blocks_for_turn',
                 '_auto_snapshot_notes_on_turn', '_emit_coverage_advisory',
                 '_scan_result_event_for_auth', '_record_permission_denials',
                 '_handle_push_signal', '_write_usage_breakdown_turn_checkpoint',
                 '_run_runtime_callbacks'):
        monkeypatch.setattr(routes, name, MagicMock())
    monkeypatch.setattr(routes._delegation_settlement, 'note_claude_turn', MagicMock())
    monkeypatch.setattr(billing, 'replay_after_exit', lambda *a: False)
    getattr(routes, reader_name)(proc, s)
    assert spent() == pytest.approx(table_cost(tokens))
