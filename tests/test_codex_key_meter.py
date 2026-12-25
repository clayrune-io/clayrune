"""Counting, stopping, settling and recovering key-billed Codex runs
(docs/CODEX_KEY_BILLING_SPEC.md sections 5 and 6). Fakes only."""
import json
import subprocess
import sys
import time

import pytest

from codex_key_fakes import MODEL, THREAD, text_of, world  # noqa: F401
from mc import codex_key_budget as budget
from mc import codex_key_meter as meter
from mc import codex_key_prices as prices

ROW = prices.rates(MODEL)


def usd(inp, cached, out, row=ROW):
    return ((inp - cached) * row['write'] + cached * row['cached'] + out * row['output']) / 1e6


def record(last, total):
    keys = ('input_tokens', 'cached_input_tokens', 'output_tokens')
    return json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
        'last_token_usage': dict(zip(keys, last)), 'total_token_usage': dict(zip(keys, total))}}})


def rollout(path, *lines, skip=None):
    path.write_text(''.join(x + '\n' for x in lines))
    return meter.Rollout(path, skip).read()


def write_rollout(world, thread, *lines):
    day = world.fake / 'sessions' / '2026' / '12' / '25'
    day.mkdir(parents=True, exist_ok=True)
    path = day / f'rollout-2026-12-25T00-00-00-{thread}.jsonl'
    path.write_text(''.join(x + '\n' for x in lines))
    return path


# ── counting ─────────────────────────────────────────────────────────────────

def test_uncached_input_is_priced_at_the_write_rate(tmp_path):
    r = rollout(tmp_path / 'r', record((1000, 400, 50), (1000, 400, 50)))
    assert r.usd(ROW) == pytest.approx((600 * 2.5 + 400 * 0.1 + 50 * 10) / 1e6)


def test_only_records_after_the_baseline_are_billed(tmp_path):
    first = record((1000, 0, 10), (1000, 0, 10))
    base = rollout(tmp_path / 'r', first).baseline()
    r = rollout(tmp_path / 'r', first, record((2000, 500, 20), (3000, 500, 30)), skip=base)
    assert r.usd(ROW) == pytest.approx(usd(2000, 500, 20))


def test_a_repeated_record_is_one_request(tmp_path):
    line = record((1000, 0, 10), (1000, 0, 10))
    r = rollout(tmp_path / 'r', line, line)
    assert len(r.requests) == 1


def test_a_request_missing_from_the_list_is_caught_by_the_running_total(tmp_path):
    r = rollout(tmp_path / 'r', record((1000, 0, 10), (5000, 0, 60)))
    assert r.usd(ROW) == pytest.approx(usd(5000, 0, 60))


def test_long_context_is_judged_per_request_not_on_the_total(tmp_path):
    two_short = rollout(tmp_path / 'a', record((200_000, 0, 10), (200_000, 0, 10)),
                        record((200_000, 0, 10), (400_000, 0, 20)))
    assert two_short.usd(ROW) == pytest.approx(usd(400_000, 0, 20))
    one_long = rollout(tmp_path / 'b', record((300_000, 0, 1000), (300_000, 0, 1000)))
    assert one_long.usd(ROW) == pytest.approx((300_000 * 2.5 * 2 + 1000 * 10 * 1.5) / 1e6)


def test_a_half_written_last_line_waits_for_its_end(tmp_path):
    path, line = tmp_path / 'r', record((1000, 0, 10), (1000, 0, 10))
    path.write_text(line[:40])
    r = meter.Rollout(path).read()
    assert r.requests == []
    with open(path, 'a') as fh:
        fh.write(line[40:] + '\n')
    assert len(r.read().requests) == 1


@pytest.mark.parametrize('line', [
    '{"type":"event_msg","payload":{"type":"token_count"',
    record(('9', 0, 0), (9, 0, 0)), record((9, 0, 0), (-9, 0, 0)), record((9, 10, 0), (9, 10, 0)),
    record((True, 0, 0), (9, 0, 0)),
    json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {}}})])
def test_a_usage_record_it_cannot_trust_is_an_error_not_a_zero(tmp_path, line):
    with pytest.raises(meter.BadUsage):
        rollout(tmp_path / 'r', line)


def test_a_total_that_goes_backwards_is_an_error(tmp_path):
    with pytest.raises(meter.BadUsage):
        rollout(tmp_path / 'r', record((9, 0, 1), (9, 0, 1)), record((1, 0, 1), (5, 0, 1)))


def test_the_words_token_count_inside_a_message_are_not_a_record(tmp_path):
    r = rollout(tmp_path / 'r', json.dumps(
        {'type': 'response_item', 'payload': {'type': 'message', 'text': '"token_count"'}}))
    assert r.records == 0


def test_a_resumed_thread_with_no_readable_file_is_refused(world):
    with pytest.raises(meter.BadUsage):
        meter.baseline_for('no-such-thread')
    assert meter.baseline_for('') == meter.empty_baseline()


# one record per answer (Codex 0.180 and later)

def answer(rid, inp, cached, out, model=MODEL):
    return json.dumps({'type': 'token_usage_record', 'payload': {
        'response_id': rid, 'model': model, 'usage': {
            'input_tokens': inp, 'cached_input_tokens': cached, 'output_tokens': out}}})


COMPACTED = json.dumps({'type': 'compacted', 'payload': {'message': ''}})


def test_a_compactions_own_request_is_counted_from_the_answer_records(tmp_path):
    """After a compaction `token_count` shows zero for it and the same total."""
    r = rollout(tmp_path / 'r',
                answer('a', 240_000, 0, 100), record((240_000, 0, 100), (240_000, 0, 100)),
                answer('b', 240_000, 200_000, 900), COMPACTED,
                record((0, 0, 0), (240_000, 0, 100)),
                answer('c', 30_000, 0, 100), record((30_000, 0, 100), (270_000, 0, 200)))
    assert len(r.requests) == 3
    assert r.usd(ROW) == pytest.approx(
        usd(240_000, 0, 100) + usd(240_000, 200_000, 900) + usd(30_000, 0, 100))


def test_one_answer_written_twice_is_billed_once(tmp_path):
    r = rollout(tmp_path / 'r', answer('a', 1000, 0, 10), answer('a', 1000, 0, 10))
    assert r.usd(ROW) == pytest.approx(usd(1000, 0, 10))


def test_without_answer_records_each_compaction_is_booked_at_a_full_request(tmp_path):
    r = rollout(tmp_path / 'r', record((240_000, 0, 100), (240_000, 0, 100)), COMPACTED,
                record((30_000, 0, 100), (270_000, 0, 200)))
    assert r.usd(ROW) == pytest.approx(usd(240_000, 0, 100) + usd(30_000, 0, 100)
                                       + prices.reserve_usd(ROW))


def test_a_compaction_of_a_thread_larger_than_the_key_window_is_priced_at_its_size(tmp_path):
    before = record((300_000, 0, 100), (300_000, 0, 100))
    base = rollout(tmp_path / 'r', before).baseline()
    r = rollout(tmp_path / 'r', before, COMPACTED, skip=base)
    assert r.usd(ROW) == pytest.approx((300_000 * 2.5 * 2 + 16_000 * 10 * 1.5) / 1e6)


OLD_TURN = (record((9000, 0, 10), (9000, 0, 10)), COMPACTED)
NEW_TURN = (answer('a', 5000, 0, 10), record((5000, 0, 10), (5000, 0, 10)), COMPACTED,
            answer('s', 5000, 0, 99))


@pytest.mark.parametrize('before', [OLD_TURN, NEW_TURN], ids=['old codex', 'new codex'])
@pytest.mark.parametrize('new', [True, False], ids=['resumed by new', 'resumed by old'])
def test_a_resumed_thread_bills_only_the_new_turn_whichever_codex_began_it(tmp_path, before, new):
    base = rollout(tmp_path / 'r', *before).baseline()
    assert rollout(tmp_path / 'r', *before, skip=base).usd(ROW) == 0
    total = base['total']['input_tokens']
    turn = [record((2000, 0, 20), (total + 2000, 0, 30))]
    if new:
        turn.insert(0, answer('z', 2000, 0, 20))
    r = rollout(tmp_path / 'r', *before, *turn, skip=json.loads(json.dumps(base)))
    assert r.usd(ROW) == pytest.approx(usd(2000, 0, 20))
    assert r.last_input() == 2000


def test_an_earlier_turns_answer_written_again_is_not_billed_again(tmp_path):
    base = rollout(tmp_path / 'r', answer('a', 1000, 0, 10)).baseline()
    r = rollout(tmp_path / 'r', answer('a', 1000, 0, 10), answer('a', 1000, 0, 10), skip=base)
    assert r.usd(ROW) == 0


def test_an_answer_from_another_model_is_never_booked_cheaper_than_its_own_price(tmp_path):
    luna, astra = prices.rates('gpt-6-luna'), prices.rates('gpt-6.3-astra')

    def cost(model, row):
        (tmp_path / 'r').write_text(answer('a', 1000, 0, 10, model) + '\n')
        return meter.Rollout(tmp_path / 'r', None, 'gpt-6-luna').read().usd(row)
    assert cost('gpt-6-luna', luna) == pytest.approx(usd(1000, 0, 10, luna))
    assert cost('gpt-6.3-astra', luna) == pytest.approx(usd(1000, 0, 10, astra))
    assert cost('unheard-of', luna) >= usd(1000, 0, 10, astra)


@pytest.mark.parametrize('line', [
    json.dumps({'type': 'token_usage_record', 'payload': {'response_id': 'a'}}),
    json.dumps({'type': 'token_usage_record', 'payload': {'usage': {}}}),
    answer('', 1, 0, 1), answer('a', -1, 0, 1), answer('a', 1, 2, 1),
    '{"type":"token_usage_record","payload":'])
def test_an_answer_record_it_cannot_trust_is_an_error_not_a_zero(tmp_path, line):
    with pytest.raises(meter.BadUsage):
        rollout(tmp_path / 'r', line)


def test_a_compacting_run_is_booked_with_its_summary_request(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'a'}, {'answer': ['r1', 240_000, 0, 100]},
                {'usage': [240_000, 0, 100]}, {'answer': ['r2', 240_000, 0, 900]},
                {'raw_rollout': COMPACTED}, {'answer': ['r3', 30_000, 0, 100]},
                {'usage': [30_000, 0, 100]}, {'done': {}}])
    world.run()
    assert world.spent() == pytest.approx(
        usd(240_000, 0, 100) + usd(240_000, 0, 900) + usd(30_000, 0, 100))


# ── stopping ─────────────────────────────────────────────────────────────────

def dead(pid, within=8.0):
    end = time.time() + within
    while time.time() < end:
        if meter.create_time(pid) is None:
            return True
        time.sleep(0.05)
    return False


def test_a_run_is_stopped_when_one_more_request_might_not_fit(world):
    """Cap 1.00. Each request costs 0.40, and one more could cost 0.535: that
    still fits after the first (0.60 left) and no longer after the second."""
    world.enable(cap_usd=1.0)
    world.exhaust()
    big = {'usage': [150_000, 0, 2_500]}
    world.plan([{'thread': 1}, {'say': 'a'}, big, {'sleep': 1}, big, {'sleep': 60}, {'done': {}}])
    _handle, session = world.dispatch()
    world.wait(session, timeout=30)
    call, = world.calls()
    assert dead(call['pid'])
    one = usd(150_000, 0, 2_500)
    cut_off = prices.next_request_usd(ROW, 150_000)
    assert world.spent() == pytest.approx(2 * one + cut_off)
    assert 'cap is reached' in text_of(session) and session['status'] == 'error'
    assert [t for t, _ in world.notices] == ['Codex: OpenAI API key cap reached']


def test_another_runs_live_spend_counts_against_this_one(world):
    world.enable(cap_usd=3.0)
    world.exhaust()
    other = world.reserve(session_id='other')
    budget.report_live(other.run_id, 2.0)
    assert isinstance(world.reserve(), budget.Refusal)      # 3 - 2 - 0.84 < 0.84
    budget.save_settings({'cap_usd': 3.8}, confirmed=True)
    world.plan([{'thread': 1}, {'say': 'a'}, {'usage': [250_000, 0, 60_000]}, {'sleep': 60}])
    _handle, session = world.dispatch()             # 3.8 - 2.0 - 1.225 < 0.785
    world.wait(session, timeout=30)
    assert 'cap is reached' in text_of(session)


def test_output_without_any_usage_record_stops_the_run(world, monkeypatch):
    monkeypatch.setattr(meter, 'USAGE_GRACE_S', 0.5)
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'a'}, {'sleep': 60}])
    _handle, session = world.dispatch()
    world.wait(session, timeout=30)
    assert 'could not count' in text_of(session)
    assert world.spent() == pytest.approx(prices.reserve_usd(ROW))


@pytest.mark.parametrize('bad', ['{"type":"event_msg","payload":{"type":"token_count",',
                                 record((9, 10, 0), (9, 10, 0))])
def test_a_usage_record_it_cannot_read_stops_the_run_and_books_the_reserve(world, bad):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'a'}, {'raw_rollout': bad}, {'sleep': 60}])
    _handle, session = world.dispatch()
    world.wait(session, timeout=30)
    assert 'could not count' in text_of(session)
    assert world.spent() == pytest.approx(prices.reserve_usd(ROW))


def test_a_ledger_damaged_during_a_run_stops_it_and_is_left_as_found(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'a'}, {'usage': [100, 0, 1]}, {'sleep': 60}])
    _handle, session = world.dispatch()
    end = time.time() + 8
    while time.time() < end and not any(r['live_usd'] for r in world.ledger()['runs'].values()):
        time.sleep(0.05)
    from mc.agent_log_file import transaction
    with transaction(budget.ledger_path()):
        budget.ledger_path().write_bytes(b'\0' * 300)
    world.wait(session, timeout=30)
    assert 'could not be used' in ' '.join(text_of(session).split())
    assert budget.ledger_path().read_bytes() == b'\0' * 300


def _run(world, **kw):
    """A run of its own on the ledger, not started."""
    held = world.reserve()
    return meter.KeyRun(run_id=held.run_id, session_id='s', model=MODEL, row=ROW,
                        reserve_usd=held.reserve_usd, baseline=meter.empty_baseline(), **kw)


def test_only_this_runs_own_process_is_ever_stopped(world, monkeypatch):
    world.enable()
    killed = []
    monkeypatch.setattr(meter, '_kill', killed.append)
    import os
    run = _run(world)
    run.stop('cap')
    assert killed == [], 'no process of its own yet'
    run2 = _run(world)
    run2.pid, run2.created = os.getpid(), 12345.0
    run2.stop('cap')
    run2._alive = lambda: True
    run2.check()
    assert killed == [], 'the pid belongs to another process now'
    run2.created = meter.create_time(os.getpid())
    run2.check()
    assert killed == [os.getpid()] and run2.stopped == 'cap'


def test_a_kill_that_fails_is_tried_again_until_the_process_is_gone(world, monkeypatch):
    """Ron is told once; the money stays held and the live spend goes on counting."""
    world.enable(cap_usd=1.9)
    thread = THREAD + '6'
    path = write_rollout(world, thread, record((250_000, 0, 60_000), (250_000, 0, 60_000)))
    proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    tries, real = [], meter._kill
    cut = []

    def kill(pid):
        tries.append(pid)
        if len(tries) == 3:         # it even goes on spending
            path.write_text(path.read_text()
                            + record((250_000, 0, 60_000), (500_000, 0, 120_000)) + '\n')
        if len(tries) < 9:
            raise PermissionError('access denied')
        real(pid)
    monkeypatch.setattr(meter, '_kill', kill)
    try:
        run = _run(world, thread_id=thread, cut=lambda: cut.append(1))
        run.start(proc.pid, alive=lambda: proc.poll() is None)
        end = time.time() + 8
        while time.time() < end and len(tries) < 7:
            if len(tries) == 5:
                assert world.ledger()['runs'][run.run_id]['live_usd'] == pytest.approx(
                    usd(500_000, 0, 120_000)), 'its spend still counts'
                assert isinstance(world.reserve(), budget.Refusal)
            time.sleep(0.02)
        assert not run.settled.is_set()
        assert run.settled.wait(15)
        assert set(tries) == {proc.pid} and len(tries) >= 9
        assert cut, 'the key is taken away at the first try'
        told = [b for t, b in world.notices if 'does not stop' in t]
        assert len(told) == 1 and str(proc.pid) in told[0]
        assert run.stopped == 'cap'
        assert world.spent() == pytest.approx(
            usd(500_000, 0, 120_000) + prices.next_request_usd(ROW, 250_000))
    finally:
        if proc.poll() is None:
            proc.kill()


# ── settling ─────────────────────────────────────────────────────────────────

def test_a_run_that_ends_badly_also_books_the_request_that_was_cut_off(world):
    world.enable()
    world.exhaust()
    world.plan([{'thread': 1}, {'say': 'a'}, {'usage': [10_000, 0, 100]}, {'exit': 3}])
    world.run()
    assert world.spent() == pytest.approx(usd(10_000, 0, 100) + prices.next_request_usd(ROW, 10_000))
    assert 'cut off' in world.ledger()['entries'][-1]['how']


def test_a_codex_that_dies_before_opening_a_conversation_costs_nothing(world):
    world.enable()
    world.exhaust()
    world.plan([{'exit': 2}])
    world.run()
    assert world.spent() == 0 and world.ledger()['runs'] == {}


def test_a_run_stopped_after_a_passing_error_books_the_request_that_was_cut_off(world):
    """Usage, then an error Codex is recovering from, then our stop."""
    world.enable(cap_usd=1.5)
    world.exhaust()
    retry = {'type': 'error', 'message': 'Reconnecting... 1/5 (429 quota exceeded)'}
    world.plan([{'thread': 1}, {'say': 'a'}, {'usage': [250_000, 0, 10_000]}, {'out': retry},
                {'sleep': 60}])
    _handle, session = world.dispatch()
    world.wait(session, timeout=30)
    assert 'cap is reached' in text_of(session)
    assert world.spent() == pytest.approx(
        usd(250_000, 0, 10_000) + prices.next_request_usd(ROW, 250_000))
    assert world.ledger().get('halt') is None


# ── after a server crash or restart ──────────────────────────────────────────

def _row(world, thread='', pid=None, created=None, baseline=None):
    held = world.reserve(thread_id=thread, baseline=baseline or meter.empty_baseline())
    assert isinstance(held, budget.Reservation), held
    if pid is not None:
        budget.attach(held.run_id, pid=pid, create_time=created)
    return held


def _gone():
    p = subprocess.Popen([sys.executable, '-c', 'pass'])
    created = meter.create_time(p.pid) or time.time()
    p.wait()
    return p.pid, created


def test_a_crash_before_settlement_is_settled_from_the_conversation_file(world):
    world.enable()
    thread = THREAD + '7'
    before = record((1000, 0, 10), (1000, 0, 10))
    done = json.dumps({'type': 'event_msg', 'payload': {'type': 'task_complete'}})
    path = write_rollout(world, thread, before)
    base = meter.baseline_for(thread)
    pid, created = _gone()
    _row(world, thread, pid, created, base)
    path.write_text(path.read_text() + record((5000, 0, 10), (6000, 0, 20)) + '\n' + done + '\n')
    meter.recover()
    assert world.spent() == pytest.approx(usd(5000, 0, 10))
    meter.recover()
    assert world.spent() == pytest.approx(usd(5000, 0, 10)), 'settled once'


def test_a_crash_with_no_readable_conversation_books_the_whole_reserve(world):
    world.enable()
    pid, created = _gone()
    held = _row(world, THREAD + '8', pid, created)
    meter.recover()
    assert world.spent() == pytest.approx(held.reserve_usd)


def test_a_crash_between_the_reservation_and_the_start_books_the_reserve(world):
    world.enable()
    held = _row(world)
    meter.recover()
    assert world.spent() == pytest.approx(held.reserve_usd) and world.ledger()['runs'] == {}


def test_a_reused_pid_is_not_taken_for_the_run(world, monkeypatch):
    world.enable()
    killed = []
    monkeypatch.setattr(meter, '_kill', killed.append)
    import os
    held = _row(world, THREAD + '9', os.getpid(), 12345.0)
    meter.recover()
    assert killed == [] and world.spent() == pytest.approx(held.reserve_usd)


def test_a_run_still_alive_after_a_restart_is_adopted_and_still_stopped_at_the_cap(world):
    world.enable(cap_usd=1.0)
    thread = THREAD + '5'
    proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    try:
        path = write_rollout(world, thread, record((1000, 0, 10), (1000, 0, 10)))
        _row(world, thread, proc.pid, meter.create_time(proc.pid))
        run, = meter.recover()
        time.sleep(0.4)
        assert proc.poll() is None and len(world.ledger()['runs']) == 1, 'adopted, not settled'
        path.write_text(path.read_text() + record((250_000, 0, 10), (251_000, 0, 20)) + '\n')
        assert run.settled.wait(15)
        assert proc.wait(5) is not None and run.stopped == 'cap'
        assert world.spent() > usd(251_000, 0, 20)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_recovery_leaves_a_damaged_ledger_alone(world):
    world.enable()
    budget.ledger_path().write_bytes(b'\0' * 200)
    assert meter.recover() == []
    assert budget.ledger_path().read_bytes() == b'\0' * 200


# ── one-shots ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('out', ['', 'noise', '{"type":"turn.completed","usage":{}}',
                                 '{"type":"turn.completed","usage":{"input_tokens":-1}}'])
def test_a_one_shot_without_a_usable_report_costs_the_reserve(out):
    assert meter.oneshot_cost(out, ROW, 0.84)[0] == 0.84


# ── the published worst case ─────────────────────────────────────────────────

@pytest.mark.parametrize('model', sorted(prices.PRICES))
def test_the_worst_case_covers_a_full_window_request_with_the_longest_answer(model):
    row = prices.rates(model)
    assert prices.overshoot_usd(row) >= prices.request_usd(
        row, input_tokens=272_000, cached_tokens=0, output_tokens=prices.MAX_OUTPUT_TOKENS)
