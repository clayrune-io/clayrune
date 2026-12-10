"""A turn killed before its `result` must still reach the ledger.

2026-12-01/02: Tobin's session ran through 12 Claude CLI processes. Every one
ended mid-turn (rollover, follow-up respawn) except the last; the transcripts
show the final record of each is a tool_result with no answer after it. No
`result` event means record_result never ran, so $59.58 of $125.75 of Fable 5.2
spend was billed by the API and never booked. The token tuples below are the
real per-turn totals from those transcripts (input, output, cache read, cache
write); booked turns were matched to the real ledger entries to the token.
"""
import io
import json
from unittest.mock import MagicMock

import pytest

from test_api_credits_session import isolated, session  # noqa: F401  (isolated is a pytest fixture)
from mc import api_credits_budget as budget
from mc import api_credits_session as billing

MODEL = 'claude-fable-5-2'

# (tokens, finished): finished = the CLI emitted a result for that turn.
TOBIN = [
    [((56, 37529, 4185928, 231285), False)],
    [((152, 87047, 12060597, 223322), False)],
    [((160, 47893, 13612152, 219918), True), ((2, 413, 237472, 4176), False)],
    [((168, 53482, 8496193, 2892248), True), ((4, 500, 374351, 8339), True),
     ((2, 404, 191508, 3864), True), ((6, 2229, 596058, 7113), True),
     ((2, 295, 202485, 6083), True), ((2, 385, 208568, 2976), True),
     ((16, 12802, 1595064, 233798), False)],
    [((88, 74329, 7937653, 237894), False)],
    [((96, 66028, 8972349, 233354), False)],
    [((66, 22753, 3712178, 110511), True), ((6, 996, 297298, 149545), True),
     ((6, 925, 318107, 133564), True), ((14, 5104, 949643, 163397), True),
     ((36, 29634, 3705588, 236055), False)],
    [((58, 67523, 5257508, 232733), False)],
    [((96, 51594, 8244968, 184613), True), ((12, 19957, 1207670, 242684), False)],
    [((66, 82002, 5929038, 605999), False)],
    [((60, 18011, 3667354, 128413), True), ((4, 676, 294227, 2686), True),
     ((46, 54711, 4630228, 233899), False)],
    [((48, 18682, 2686634, 113698), True), ((4, 666, 265247, 3142), True),
     ((44, 20154, 3413618, 38295), True), ((4, 600, 347362, 2346), True),
     ((26, 13479, 2296071, 180463), True), ((14, 3346, 1235600, 188697), True)],
]


def usage(tokens):
    i, o, r, w = tokens
    return {'input_tokens': i, 'output_tokens': o,
            'cache_read_input_tokens': r, 'cache_creation_input_tokens': w}


def assistant(msg_id, tokens, model=MODEL):
    return {'type': 'assistant', 'message': {'id': msg_id, 'model': model, 'role': 'assistant',
            'content': [], 'usage': usage(tokens)}}


def result(total, tokens):
    return {'type': 'result', 'is_error': False, 'total_cost_usd': total,
            'model': MODEL, 'usage': usage(tokens)}


def table_cost(tokens) -> float:
    cost = budget.cost_usd(MODEL, usage(tokens))
    assert cost is not None
    return cost


def halves(tokens):
    first = tuple(t // 2 for t in tokens)
    return first, tuple(t - h for t, h in zip(tokens, first))


def feed_turn(s, proc_cost, tag, tokens, finished, running_total):
    """What a reader sees for one turn: assistant messages, then maybe a result."""
    a, b = halves(tokens)
    billing.note_assistant(s, proc_cost, assistant(f'{tag}-a', a))
    billing.note_assistant(s, proc_cost, assistant(f'{tag}-b', b))
    if finished:
        running_total += table_cost(tokens)
        billing.record_result(s, result(running_total, tokens), proc_cost)
    return running_total


def spent():
    return budget.status()['cycle']['session_spent_usd']


def test_tobin_sequence_books_every_killed_turn(isolated):
    s = session(billing='credits', trigger_type='dispatch')
    finished_only = 0.0
    everything = 0.0
    for n, process in enumerate(TOBIN):
        proc_cost, total = {}, 0.0   # a new CLI process: its own counter
        for m, (tokens, finished) in enumerate(process):
            total = feed_turn(s, proc_cost, f'p{n}t{m}', tokens, finished, total)
            everything += table_cost(tokens)
            finished_only += table_cost(tokens) if finished else 0
        billing.settle_unfinished(s, proc_cost)   # the reader ending
    assert finished_only == pytest.approx(66.17, abs=0.01)   # what the ledger held
    assert everything == pytest.approx(125.75, abs=0.01)     # what the transcripts hold
    assert spent() == pytest.approx(everything, abs=1e-6)


def test_result_books_the_turn_so_exit_does_not_book_it_again(isolated):
    s = session(billing='credits')
    proc_cost = {}
    feed_turn(s, proc_cost, 't0', (10, 1000, 500_000, 20_000), True, 0.0)
    before = spent()
    assert billing.settle_unfinished(s, proc_cost) == 0
    assert spent() == before


def test_settle_twice_books_once(isolated):
    s = session(billing='credits')
    proc_cost = {}
    billing.note_assistant(s, proc_cost, assistant('m1', (2, 400, 200_000, 4000)))
    first = billing.settle_unfinished(s, proc_cost)
    assert first == pytest.approx(table_cost((2, 400, 200_000, 4000)))
    assert billing.settle_unfinished(s, proc_cost) == 0
    assert spent() == pytest.approx(first)


def test_streamed_message_repeats_its_id_last_usage_wins(isolated):
    s = session(billing='credits')
    proc_cost = {}
    billing.note_assistant(s, proc_cost, assistant('m1', (2, 1, 200_000, 4000)))
    billing.note_assistant(s, proc_cost, assistant('m1', (2, 400, 200_000, 4000)))
    billing.settle_unfinished(s, proc_cost)
    assert spent() == pytest.approx(table_cost((2, 400, 200_000, 4000)))


def test_subscription_process_notes_and_books_nothing(isolated):
    s = session(billing='subscription')
    proc_cost = {}
    billing.note_assistant(s, proc_cost, assistant('m1', (2, 400, 200_000, 4000)))
    assert proc_cost == {}
    assert billing.settle_unfinished(s, proc_cost) == 0
    assert spent() == 0


def test_unpriced_and_synthetic_messages_are_not_booked(isolated):
    s = session(billing='credits')
    proc_cost = {}
    billing.note_assistant(s, proc_cost, assistant('m1', (2, 400, 200_000, 4000), model='claude-nope-9'))
    billing.note_assistant(s, proc_cost, assistant('m2', (0, 0, 0, 0), model='<synthetic>'))
    billing.note_assistant(s, proc_cost, {'type': 'assistant', 'message': {'id': 'm3', 'model': MODEL}})
    assert billing.settle_unfinished(s, proc_cost) == 0
    assert spent() == 0


def test_garbage_never_raises(isolated):
    s = session(billing='credits')
    billing.note_assistant(s, {}, {'message': 'x'})
    billing.note_assistant(s, None, assistant('m1', (1, 1, 1, 1)))  # type: ignore[arg-type]
    assert billing.settle_unfinished(s, None) == 0  # type: ignore[arg-type]
    assert billing.settle_unfinished(s, {billing._INFLIGHT: {'m': {'bad': 1}}}) == 0


@pytest.mark.parametrize('reader_name', ['_read_agent_stream', '_read_agent_stream_b'])
def test_real_reader_books_a_turn_whose_process_died_before_its_result(reader_name, isolated,
                                                                      tmp_data_dir, monkeypatch):
    import server  # noqa: F401
    from mc.blueprints import agent_routes as routes
    tokens = (16, 12802, 1_595_064, 233_798)
    proc = MagicMock(pid=-1)
    proc.stdout = io.StringIO(json.dumps(assistant('m1', tokens)) + '\n')   # then EOF: killed
    proc.wait.return_value = -9
    s = session(billing='credits', proc=proc, status='running', log_lines=[])
    for name in ('_log_agent_completion', '_run_runtime_callbacks'):
        monkeypatch.setattr(routes, name, MagicMock())
    monkeypatch.setattr(billing, 'replay_after_exit', lambda *a: False)
    getattr(routes, reader_name)(proc, s)
    assert spent() == pytest.approx(table_cost(tokens))
    assert not any('stream error' in line for line in s['log_lines'])


@pytest.mark.parametrize('reader_name', ['_read_agent_stream', '_read_agent_stream_b'])
def test_real_reader_does_not_book_a_finished_turn_twice(reader_name, isolated, tmp_data_dir, monkeypatch):
    import server  # noqa: F401
    from mc.blueprints import agent_routes as routes
    tokens = (6, 925, 318_107, 133_564)
    proc = MagicMock(pid=-1)
    proc.stdout = io.StringIO(json.dumps(assistant('m1', tokens)) + '\n'
                              + json.dumps(result(table_cost(tokens), tokens)) + '\n')
    proc.wait.return_value = 0
    s = session(billing='credits', proc=proc, status='running', log_lines=[])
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
