"""A slot claimed by a server that then died must still be run, once (MC-1284).

Seen 2026-11-19: a forced restart landed between the claim and the dispatch. The
claim file read as "taken" from then on, so the run never happened and nothing
said so. The mechanism is mc/schedule_claims.py.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from mc import schedule_claims as sc
from mc.agent_shim import proc_create_time
from mc.blueprints import scheduler_routes as sr
from test_scheduler_routes import (  # noqa: F401  (ctx is a pytest fixture)
    ctx, _DispatchRecorder, _OneShotStop, _seed_schedules)  # pyright: ignore

SID = '99f1ae73'
SLOT = '2026-08-30T11:00:00Z'

# Claims one slot in its own process. Protocol: print "ready", wait for a line,
# claim, print the verdict, stay alive until stdin closes.
_CLAIMANT = r'''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding='utf-8', errors='replace')
from mc import schedule_claims as sc
from mc import core
core._log = sc._log = lambda *a, **k: None
print('ready', flush=True)
sys.stdin.readline()
print(int(sc.claim(lambda: Path(sys.argv[2]), sys.argv[3], sys.argv[4])), flush=True)
sys.stdin.readline()
'''


@pytest.fixture(autouse=True)
def _clean_held():
    sc._held.clear()
    yield
    sc._held.clear()


@pytest.fixture
def cdir(tmp_path, monkeypatch):
    d = tmp_path / '.schedule_claims'
    monkeypatch.setattr(sr, 'CLAIMS_DIR', d)
    return d


def _spawn(cdir, sched_id=SID, slot=SLOT):
    p = subprocess.Popen(
        [sys.executable, '-c', _CLAIMANT, str(REPO), str(cdir), sched_id, slot],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding='utf-8')
    assert p.stdout.readline().strip() == 'ready'
    return p


def _go(p):
    p.stdin.write('go\n')
    p.stdin.flush()


def _finish(p):
    p.stdin.close()
    p.wait(timeout=30)
    p.stdout.close()


def _die_holding(cdir, sched_id=SID, slot=SLOT):
    """Another process claims the slot and exits without marking it."""
    p = _spawn(cdir, sched_id, slot)
    _go(p)
    assert p.stdout.readline().strip() == '1'
    _finish(p)


def _claim(sched_id=SID, slot=SLOT):
    return sr._claim_slot(sched_id, slot)


def _claim_path(cdir, generation=0, sched_id=SID, slot=SLOT):
    return sc._path(cdir, sc._key(sched_id, slot), generation)


def _write_claim(cdir, pid, start, sched_id=SID, slot=SLOT):
    cdir.mkdir(parents=True, exist_ok=True)
    _claim_path(cdir, sched_id=sched_id, slot=slot).write_text(json.dumps(
        {'v': 2, 'sched_id': sched_id, 'slot': slot, 'pid': pid, 'start': start}) + '\n',
        encoding='utf-8')


# ── the decision table ───────────────────────────────────────────────────────

def test_claim_of_a_dead_process_is_taken_over_once(cdir):
    _die_holding(cdir)
    assert _claim() is True
    assert _claim_path(cdir, 1).exists()
    assert _claim() is False


def test_two_processes_racing_a_dead_claim_yield_one_takeover(cdir):
    for n in range(3):
        slot = f'2026-09-0{n + 1}T11:00:00Z'
        _die_holding(cdir, slot=slot)
        racers = [_spawn(cdir, slot=slot) for _ in range(2)]
        try:
            for p in racers:
                _go(p)
            # Both stay alive until both have answered: a winner that exited
            # early would be a second dead claimant, rightly taken over.
            results = [p.stdout.readline().strip() for p in racers]
        finally:
            for p in racers:
                _finish(p)
        assert sorted(results) == ['0', '1'], results


def test_live_claimant_is_respected(cdir):
    p = _spawn(cdir)
    try:
        _go(p)
        assert p.stdout.readline().strip() == '1'
        assert _claim() is False
        assert not _claim_path(cdir, 1).exists()
    finally:
        _finish(p)
    assert _claim() is True          # ...until it dies


def test_dispatched_claim_of_a_dead_process_is_not_rerun(cdir):
    _die_holding(cdir)
    with open(_claim_path(cdir), 'a', encoding='utf-8') as fh:
        fh.write('dispatched at=2026-08-30T11:00:01Z\n')
    assert _claim() is False


def test_settle_marks_the_claim(cdir):
    assert _claim() is True
    sr._settle_slot(SID, SLOT)
    lines = _claim_path(cdir).read_text(encoding='utf-8').splitlines()
    assert lines[1].startswith('dispatched at=')
    assert not sc._held


def test_settle_without_a_claim_writes_nothing(cdir):
    sr._settle_slot(SID, SLOT)
    assert not cdir.exists()


def test_reused_pid_does_not_keep_a_claim_alive(cdir):
    """The pid is alive (it is ours) but started at another time."""
    me = os.getpid()
    _write_claim(cdir, me, proc_create_time(me) - 3600)
    assert _claim() is True


def test_live_pid_with_no_recorded_start_is_left_alone(cdir):
    _write_claim(cdir, os.getpid(), None)
    assert _claim() is False


@pytest.mark.parametrize('body', [
    f'{SID} {SLOT} pid=999999 at=2026-08-30T11:00:00Z\n',     # pre-MC-1284
    '',                                                        # died before writing
    '{"v": 2, "pid"',                                          # half a line
    '[1]\n',
])
def test_old_or_unreadable_claim_counts_as_dispatched(cdir, body):
    cdir.mkdir(parents=True)
    _claim_path(cdir).write_text(body, encoding='utf-8')
    assert _claim() is False
    assert not _claim_path(cdir, 1).exists()


def test_prune_keeps_a_whole_slot_while_any_generation_is_recent(cdir):
    cdir.mkdir(parents=True)
    first, second = _claim_path(cdir), _claim_path(cdir, 1)
    first.write_text('x', encoding='utf-8')
    second.write_text('x', encoding='utf-8')
    stale = time.time() - 30 * 86400
    os.utime(first, (stale, stale))
    sr._prune_claims(keep_days=7)
    assert first.exists() and second.exists()
    os.utime(second, (stale, stale))
    sr._prune_claims(keep_days=7)
    assert not first.exists() and not second.exists()


# ── through the scheduler loop ───────────────────────────────────────────────

DUE = '2020-01-01T00:00:00Z'


def _row(**over):
    row = {'id': SID, 'project_id': 'p1', 'task': 'do the thing', 'enabled': True,
           'schedule_type': 'interval', 'interval_minutes': 60, 'next_run': DUE}
    row.update(over)
    return row


def _tick(ctx, monkeypatch, cdir):
    from mc import state
    monkeypatch.setitem(state.CONFIG, 'scheduler_paused', False)
    monkeypatch.setattr(ctx.sr, 'CLAIMS_DIR', cdir)
    monkeypatch.setattr(ctx.sr, '_scheduler_stop', _OneShotStop())
    ctx.sr._scheduler_loop()
    return json.loads(ctx.sched_path.read_text(encoding='utf-8'))


def _marked(cdir, generation=0):
    text = _claim_path(cdir, generation, slot=DUE).read_text(encoding='utf-8')
    return '\ndispatched at=' in text


def test_loop_runs_a_slot_whose_claimant_died_and_marks_it(ctx, monkeypatch, cdir):
    rec = _DispatchRecorder()
    ctx.sr._dispatch_agent_internal = rec
    _die_holding(cdir, slot=DUE)
    _seed_schedules(ctx, [_row()])
    rows = _tick(ctx, monkeypatch, cdir)
    assert len(rec.calls) == 1
    assert rows[0]['last_run'] and rows[0]['next_run'] != DUE
    assert _marked(cdir, 1)


def test_loop_marks_a_failed_fire(ctx, monkeypatch, cdir):
    ctx.sr._dispatch_agent_internal = _DispatchRecorder(raise_exc=RuntimeError('boom'))
    _seed_schedules(ctx, [_row()])
    assert _tick(ctx, monkeypatch, cdir)[0]['last_error'] == 'boom'
    assert _marked(cdir)


def test_loop_marks_a_steward_skip(ctx, monkeypatch, cdir):
    """The `continue` that leaves the loop body early."""
    rec = _DispatchRecorder()
    ctx.sr._dispatch_agent_internal = rec
    monkeypatch.setattr(ctx.sr, '_steward_cycle_task', lambda pid: ('task', True))
    monkeypatch.setattr(ctx.sr, '_steward_cycle_running', lambda pid: True)
    monkeypatch.setattr(ctx.sr, '_skipped_by_condition', lambda *a: False)
    _seed_schedules(ctx, [_row(steward=True)])
    _tick(ctx, monkeypatch, cdir)
    assert rec.calls == []
    assert _marked(cdir)


def test_loop_marks_a_claim_when_an_unexpected_error_escapes(ctx, monkeypatch, cdir):
    ctx.sr._dispatch_agent_internal = _DispatchRecorder(raise_exc=RuntimeError('boom'))

    def _explode(*a):
        raise OSError('activity log unwritable')

    monkeypatch.setattr(ctx.sr, '_log_agent_activity', _explode)
    _seed_schedules(ctx, [_row()])
    _tick(ctx, monkeypatch, cdir)
    assert _marked(cdir)
    assert not sc._held


def test_role_timer_marks_its_claim_before_saving_the_row(cdir, monkeypatch):
    from datetime import datetime, timezone
    from mc import steward_role_dispatch as d
    seen = []

    def _fire(scheduler, sched_id):
        seen.append(sched_id)
        raise RuntimeError('refused')

    def _no_save():
        text = _claim_path(cdir, slot=DUE).read_text(encoding='utf-8')
        seen.append('\ndispatched at=' in text)
        raise OSError('stop here')

    monkeypatch.setattr(d, 'fire', _fire)
    monkeypatch.setattr('mc.steward_role_writes._schedules', _no_save)
    monkeypatch.setattr(sr, '_skipped_by_condition', lambda *a: False)
    row = {'id': SID, 'enabled': True, 'schedule_type': 'interval', 'next_run': DUE}
    with pytest.raises(OSError):
        d.timer_tick(sr, row, datetime.now(timezone.utc), False)
    assert seen == [SID, True]
