"""MC-1174: a Clayrune-side stall guard for sessions that own a multi-unit plan.

Incident 2026-11-12: a Dave session ended a turn with ready plan units and zero
children in flight, so nothing woke it for 3h20m. The guard reads a STRUCTURED
plan record (mc/plan_record.py, one JSON file per session outside data/projects)
at turn end and delivers one follow-up turn when units are pending and nothing
is in flight. These tests pin:

1. the record: validation, atomic round trip, one file per session, guard
   state resets when the plan changes;
2. the check fires with pending units and no live child;
3. it does not fire with a live child, a waiting_ron unit, the flag off, no plan,
   nothing pending, an open job/background task, or after two unchanged checks;
4. the turn-end hook is inert for a session that never wrote a plan and never
   runs the check on the caller's thread.
"""
import sys
import threading
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import plan_record as pr  # noqa: E402


@pytest.fixture()
def base(tmp_path):
    return tmp_path / 'plan_records'


def _units(*pairs):
    return [{'id': i, 'title': f'unit {i}', 'state': s} for i, s in pairs]


def _session(sid='S1', status='idle', **extra):
    return {'session_id': sid, 'project_id': 'p1', 'status': status, **extra}


class Deliver:
    """Records every follow-up the guard would send."""

    def __init__(self, ok=True):
        self.sent = []
        self.ok = ok

    def __call__(self, session, message):
        self.sent.append((session['session_id'], message))
        return (True, '') if self.ok else (False, 'boom')


def _check(base, session, sessions=None, config=None, deliver=None, extra=None):
    deliver = deliver if deliver is not None else Deliver()
    cfg = {pr.CONFIG_KEY: True} if config is None else config
    sessions = sessions if sessions is not None else {session['session_id']: session}
    out = pr.check_turn_end(session, sessions, cfg, deliver, extra_in_flight=extra, base=base)
    return out, deliver


# ── 1. the record ────────────────────────────────────────────────────────────

def test_round_trip_and_shape(base):
    plan, err = pr.write('S1', 'p1', _units(('a', 'pending'), ('b', 'done')), base=base)
    assert err == '' and plan['session_id'] == 'S1' and plan['project_id'] == 'p1'
    got = pr.read('S1', base=base)
    assert [u['id'] for u in got['units']] == ['a', 'b']
    assert got['updated_at']
    assert (base / 'S1.json').is_file()


def test_read_missing_is_none(base):
    assert pr.read('nope', base=base) is None


@pytest.mark.parametrize('units', [
    'not a list',
    [{'id': '', 'title': 't', 'state': 'pending'}],
    [{'id': 'a', 'title': 't', 'state': 'weird'}],
    [{'id': 'a', 'title': 't', 'state': 'pending'}, {'id': 'a', 'title': 't2', 'state': 'done'}],
    [{'id': 'a', 'title': 't', 'state': 'pending', 'child_session_id': 7}],
    [42],
    [{'id': 'x' * 65, 'title': 't', 'state': 'pending'}],
])
def test_invalid_units_refused_and_nothing_written(base, units):
    plan, err = pr.write('S1', 'p1', units, base=base)
    assert plan is None and err
    assert not (base / 'S1.json').exists()


def test_too_many_units_refused(base):
    plan, err = pr.write('S1', 'p1', [{'id': str(i), 'title': 't', 'state': 'pending'}
                                      for i in range(pr.MAX_UNITS + 1)], base=base)
    assert plan is None and 'units' in err


@pytest.mark.parametrize('sid', ['', '../x', 'a/b', 'a\\b', 'x' * 200, 'a b'])
def test_unsafe_session_id_refused(base, sid):
    with pytest.raises(ValueError):
        pr.plan_path(sid, base=base)


def test_one_file_per_session(base):
    pr.write('S1', 'p1', _units(('a', 'pending')), base=base)
    pr.write('S2', 'p1', _units(('z', 'done')), base=base)
    assert pr.read('S1', base=base)['units'][0]['id'] == 'a'
    assert pr.read('S2', base=base)['units'][0]['id'] == 'z'


def test_not_inside_data_projects():
    # CLAUDE.md DATA_DIR rule: a stray *.json in data/projects is a malformed
    # "project". The default location must be a SIBLING of it.
    from mc import memory
    d = pr.plan_dir()
    assert d.name == 'plan_records'
    assert d != memory.DATA_DIR and memory.DATA_DIR not in d.parents


def test_corrupt_file_reads_as_none(base):
    base.mkdir(parents=True)
    (base / 'S1.json').write_text('{not json', encoding='utf-8')
    assert pr.read('S1', base=base) is None


# ── 2. fires: pending units, nothing in flight ───────────────────────────────

def test_fires_with_pending_units_and_no_live_child(base):
    pr.write('S1', 'p1', _units(('u1', 'pending'), ('u2', 'pending'), ('u3', 'done')), base=base)
    out, d = _check(base, _session())
    assert out == 'sent'
    assert len(d.sent) == 1
    sid, msg = d.sent[0]
    assert sid == 'S1'
    assert msg.startswith('[Plan check] 2 unit(s) still pending and nothing is in flight: u1, u2.')
    assert 'Dispatch the next one' in msg and 'waiting_ron' in msg


def test_ended_child_does_not_count_as_in_flight(base):
    pr.write('S1', 'p1', _units(('u1', 'pending'), ('u0', 'dispatched')), base=base)
    sessions = {'S1': _session(), 'C1': _session('C1', status='idle', _spawned_by='S1'),
                'C2': _session('C2', status='completed', _notify_session='S1')}
    out, d = _check(base, sessions['S1'], sessions)
    assert out == 'sent' and len(d.sent) == 1


def test_a_dispatched_unit_whose_child_ended_is_not_pending(base):
    # Only the existing callback covers it; the plan check counts 'pending' only.
    pr.write('S1', 'p1', _units(('u0', 'dispatched')), base=base)
    out, d = _check(base, _session())
    assert out == 'nothing_pending' and d.sent == []


# ── 3. does not fire ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('link', [{'_spawned_by': 'S1'}, {'_notify_session': 'S1'}])
def test_live_child_blocks_the_check(base, link):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    sessions = {'S1': _session(), 'C1': _session('C1', status='running', **link)}
    out, d = _check(base, sessions['S1'], sessions)
    assert out == 'child_in_flight' and d.sent == []


def test_child_named_only_in_the_plan_blocks_the_check(base):
    units = [{'id': 'u1', 'title': 't', 'state': 'pending'},
             {'id': 'u0', 'title': 't', 'state': 'dispatched', 'child_session_id': 'C9'}]
    pr.write('S1', 'p1', units, base=base)
    sessions = {'S1': _session(), 'C9': _session('C9', status='running')}
    out, d = _check(base, sessions['S1'], sessions)
    assert out == 'child_in_flight' and d.sent == []


def test_someone_elses_running_session_does_not_block(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    sessions = {'S1': _session(), 'X': _session('X', status='running', _spawned_by='OTHER')}
    out, d = _check(base, sessions['S1'], sessions)
    assert out == 'sent'


def test_waiting_ron_blocks_the_check(base):
    pr.write('S1', 'p1', _units(('u1', 'pending'), ('u2', 'waiting_ron')), base=base)
    out, d = _check(base, _session())
    assert out == 'waiting_ron' and d.sent == []


def test_flag_off_blocks_the_check(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    out, d = _check(base, _session(), config={pr.CONFIG_KEY: False})
    assert out == 'disabled' and d.sent == []


def test_flag_defaults_on_when_absent_from_config(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    out, d = _check(base, _session(), config={})
    assert out == 'sent'


def test_no_plan_is_inert(base):
    out, d = _check(base, _session())
    assert out == 'no_plan' and d.sent == []


def test_all_done_or_dropped_is_quiet(base):
    pr.write('S1', 'p1', _units(('u1', 'done'), ('u2', 'dropped')), base=base)
    out, d = _check(base, _session())
    assert out == 'nothing_pending' and d.sent == []


def test_open_job_or_background_task_blocks_the_check(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    out, d = _check(base, _session(), extra=lambda s: 1)
    assert out == 'child_in_flight' and d.sent == []


@pytest.mark.parametrize('session', [
    _session(status='running'), _session(status='stopped'), _session(status='error'),
    _session(waiting_for_question=True),
])
def test_session_not_at_rest_is_left_alone(base, session):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    out, d = _check(base, session)
    assert out == 'not_idle' and d.sent == []


def test_two_unchanged_checks_stop_the_reprompting(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    d = Deliver()
    s = _session()
    outs = [_check(base, s, deliver=d)[0] for _ in range(4)]
    assert outs == ['sent', 'sent', 'stalled', 'stalled']
    assert len(d.sent) == 2, 'no third prompt for a plan nobody touched'
    guard = pr.read('S1', base=base)['guard']
    assert guard['stalled'] is True and guard['checks_sent'] == 2
    assert pr.is_stalled('S1', base=base) is True


def test_changing_the_plan_rearms_the_guard(base):
    pr.write('S1', 'p1', _units(('u1', 'pending'), ('u2', 'pending')), base=base)
    d = Deliver()
    s = _session()
    for _ in range(3):
        _check(base, s, deliver=d)
    assert pr.is_stalled('S1', base=base)
    # the agent makes progress: u1 done. Same session, new state.
    pr.write('S1', 'p1', _units(('u1', 'done'), ('u2', 'pending')), base=base)
    assert pr.is_stalled('S1', base=base) is False
    out, _ = _check(base, s, deliver=d)
    assert out == 'sent' and len(d.sent) == 3


def test_rewriting_an_identical_plan_does_not_rearm(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    d = Deliver()
    s = _session()
    for _ in range(3):
        _check(base, s, deliver=d)
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)   # a no-op rewrite
    assert pr.is_stalled('S1', base=base) is True
    assert _check(base, s, deliver=d)[0] == 'stalled'


def test_failed_delivery_is_not_counted_as_a_check(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    bad = Deliver(ok=False)
    out, _ = _check(base, _session(), deliver=bad)
    assert out == 'deliver_failed'
    assert (pr.read('S1', base=base).get('guard') or {}).get('checks_sent', 0) == 0


# ── 4. the turn-end hook ─────────────────────────────────────────────────────

class _Spawn:
    """Stands in for threading.Thread: records instead of running."""
    started = []

    def __init__(self, target=None, **kw):
        self.target = target

    def start(self):
        _Spawn.started.append(self.target)


def test_hook_is_inert_without_a_plan(base, monkeypatch):
    _Spawn.started = []
    ran = pr.on_turn_end(_session(), {}, {pr.CONFIG_KEY: True}, Deliver(), base=base, spawn=_Spawn)
    assert ran is False and _Spawn.started == []


def test_hook_is_inert_with_the_flag_off(base):
    _Spawn.started = []
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    ran = pr.on_turn_end(_session(), {}, {pr.CONFIG_KEY: False}, Deliver(), base=base, spawn=_Spawn)
    assert ran is False and _Spawn.started == []


def test_hook_defers_the_check_off_the_callers_thread(base):
    _Spawn.started = []
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    d = Deliver()
    s = _session()
    ran = pr.on_turn_end(s, {'S1': s}, {pr.CONFIG_KEY: True}, d, base=base, spawn=_Spawn)
    assert ran is True and len(_Spawn.started) == 1
    assert d.sent == [], 'nothing delivered on the reader thread'
    _Spawn.started[0]()
    assert len(d.sent) == 1


def test_hook_with_a_real_thread_delivers_once(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)
    d = Deliver()
    done = threading.Event()
    real = d.__call__

    def deliver(session, message):
        try:
            return real(session, message)
        finally:
            done.set()

    s = _session()
    assert pr.on_turn_end(s, {'S1': s}, {pr.CONFIG_KEY: True}, deliver, base=base) is True
    assert done.wait(5)
    assert len(d.sent) == 1


def test_hook_never_raises(base):
    pr.write('S1', 'p1', _units(('u1', 'pending')), base=base)

    def boom(session, message):
        raise RuntimeError('x')

    s = _session()
    # the check itself runs on the thread; a raising deliver must not escape
    pr.on_turn_end(s, {'S1': s}, {pr.CONFIG_KEY: True}, boom, base=base, spawn=_Spawn)
    _Spawn.started.pop()()          # run the deferred check: must swallow, not raise
    assert pr.on_turn_end({'session_id': None}, {}, {}, boom, base=base) is False
