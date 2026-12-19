"""mc/schedule_alarm.py + mc/health_notice.py."""

import threading
from datetime import datetime, timedelta, timezone

import pytest

from mc import health_notice
from mc.schedule_alarm import ScheduleAlarm

T0 = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)


class FakePush:
    def __init__(self):
        self._notif_lock = threading.Lock()
        self.rows, self.pushed, self.fail = [], [], False

    def _append_notification(self, **kw):
        if self.fail:
            return False
        self.rows.append(kw)
        return True

    def _notify_push(self, title, body, **kw):
        self.pushed.append((title, body))

    def _load_notifications(self):
        return list(self.rows)

    def _save_notifications(self, items):
        self.rows = list(items)


@pytest.fixture
def push(tmp_path):
    p = FakePush()
    health_notice.wire(tmp_path / 'health_alarms.json', p)
    yield p
    health_notice.wire(tmp_path / 'unused.json', None)


class Rig:
    def __init__(self, *schedules, runs=(), workflow_runs=(), paused=False,
                 next_fn=None, workflows=('wf1',)):
        self.schedules, self.runs = list(schedules), list(runs)
        self.workflow_runs = list(workflow_runs)
        self.workflows = set(workflows)
        self.paused = paused
        self.alarm = ScheduleAlarm(
            load_schedules=lambda: self.schedules,
            load_agent_log=lambda pid: self.runs,
            compute_next_run=next_fn or (lambda s: 'later'),
            is_paused=lambda: self.paused,
            is_role=lambda s: bool(s.get('role')),
            load_workflow_runs=lambda wid: self.workflow_runs,
            workflow_exists=lambda wid: wid in self.workflows)
        self.now = T0

    def check(self, after=0, times=1):
        for _ in range(times):
            self.now += timedelta(seconds=after)
            self.alarm.check(self.now)


def sched(**over):
    row = {'id': 's1', 'project_id': 'p1', 'task': 'Morning report\nmore',
           'enabled': True, 'schedule_type': 'daily',
           'next_run': '2026-01-06T09:00:00Z'}
    row.update(over)
    return row


def run(ts, status, summary=''):
    return {'trigger_id': 's1', 'ts': ts, 'status': status, 'summary': summary}


def test_healthy_schedule_is_silent(push):
    rig = Rig(sched())
    rig.check(300, times=4)
    assert push.rows == []


def test_dispatch_error_raises_once_with_reason_then_clears(push):
    rig = Rig(sched(last_error='provider usage limit', last_error_at='2026-01-05T11:00:00Z'))
    rig.check(300, times=4)
    assert len(push.rows) == 1 and len(push.pushed) == 1
    assert push.rows[0]['title'] == 'Scheduled task did not run'
    assert push.rows[0]['body'] == 'Morning report: failed to start: provider usage limit'
    assert [a['key'] for a in health_notice.active()] == ['schedule:s1']
    del rig.schedules[0]['last_error']
    rig.check(300)
    assert push.rows == [] and health_notice.active() == []


def test_overdue_needs_two_awake_checks(push):
    rig = Rig(sched(next_run='2026-01-05T09:00:00Z'))
    rig.check(300)
    assert push.rows == []
    rig.check(300)
    assert len(push.rows) == 1
    assert 'the scheduler has not run it' in push.rows[0]['body']
    rig.schedules[0]['next_run'] = '2026-01-06T09:00:00Z'
    rig.check(300)
    assert push.rows == []


def test_overdue_right_after_sleep_is_silent(push):
    rig = Rig(sched(next_run='2026-01-06T09:00:00Z'))
    rig.check(300, times=2)
    # Asleep for a day: the first check back finds the row overdue, then the
    # scheduler rolls it forward before the second.
    rig.check(86400)
    assert push.rows == []
    rig.schedules[0]['next_run'] = '2026-01-08T09:00:00Z'
    rig.check(300, times=3)
    assert push.rows == []


def test_long_gap_restarts_the_overdue_clock(push):
    rig = Rig(sched(next_run='2026-01-05T09:00:00Z'))
    rig.check(300)
    rig.check(4000)          # slept between the two observations
    assert push.rows == []


@pytest.mark.parametrize('row', [
    sched(enabled=False, next_run='2026-01-01T09:00:00Z'),
    sched(enabled=False, last_error='x', last_error_at='2026-01-05T11:00:00Z'),
    sched(role=True, next_run='2026-01-01T09:00:00Z'),
    sched(schedule_type='once', enabled=False, next_run=None),
])
def test_paused_role_and_finished_rows_are_silent(push, row):
    rig = Rig(row, runs=[run('2026-01-01', 'error'), run('2026-01-02', 'error')])
    rig.check(300, times=4)
    assert push.rows == []


def test_master_pause_is_silent_and_keeps_what_is_up(push):
    rig = Rig(sched(last_error='boom'))
    rig.check(300)
    rig.paused = True
    rig.schedules[0]['next_run'] = '2026-01-01T09:00:00Z'
    rig.check(300, times=4)
    assert len(push.rows) == 1 and len(push.pushed) == 1
    rig.paused = False
    rig.check(300)
    assert len(push.pushed) == 1


def test_failed_one_shot_the_scheduler_disabled_is_reported(push):
    rig = Rig(sched(schedule_type='once', enabled=False, next_run=None,
                    last_error='no engine', last_error_at='2026-01-05T11:00:00Z'))
    rig.check(300, times=2)
    assert len(push.rows) == 1 and 'no engine' in push.rows[0]['body']
    rig.schedules.clear()
    rig.check(300)
    assert push.rows == []


def test_enabled_row_that_can_never_run(push):
    rig = Rig(sched(next_run=None), next_fn=lambda s: None)
    rig.check(300)
    assert push.rows == []
    rig.check(300)
    assert push.rows[0]['title'] == 'Scheduled task will never run'


def test_one_error_is_not_a_pattern(push):
    rig = Rig(sched(), runs=[run('2026-01-01', 'completed'), run('2026-01-02', 'error')])
    rig.check(300, times=3)
    assert push.rows == []


def test_two_errors_in_a_row_then_success_clears(push):
    rig = Rig(sched(), runs=[run('2026-01-01', 'error', 'mailbox refused\ntrace'),
                             run('2026-01-02', 'error', 'mailbox refused\ntrace')])
    rig.check(300)
    assert push.rows[0]['body'] == ('Morning report: the last 2 runs ended in error: '
                                    'mailbox refused')
    rig.runs.append(run('2026-01-03', 'stopped'))      # neither way
    rig.check(300)
    assert len(push.rows) == 1
    rig.runs.append(run('2026-01-04', 'completed'))
    rig.check(300)
    assert push.rows == []


def test_one_continued_row_rewritten_each_fire_still_counts(push):
    rig = Rig(sched(), runs=[run('2026-01-01', 'error')])
    rig.check(300, times=3)          # the same row seen again is one failure
    assert push.rows == []
    rig.runs[0] = run('2026-01-02', 'running')
    rig.check(300)
    rig.runs[0] = run('2026-01-02T10', 'error')
    rig.check(300)
    assert 'the last 2 runs' in push.rows[0]['body']


def wf_run(day, status, trigger='schedule', error=''):
    return {'id': f'run-{day}', 'created': f'2026-01-0{day}', 'status': status,
            'trigger_type': trigger,
            'steps': {'fetch': {'status': status, 'error': error}}}


def test_failed_scheduled_workflow_runs_count(push):
    rig = Rig(sched(workflow_id='wf1'),
              workflow_runs=[wf_run(1, 'failed', error='usage_limit'),
                             wf_run(2, 'failed', error='usage_limit')])
    rig.check(300)
    assert push.rows[0]['body'] == ('Morning report: the last 2 runs ended in error: '
                                    'usage_limit')
    rig.workflow_runs.append(wf_run(3, 'completed'))
    rig.check(300)
    assert push.rows == []


def test_hand_started_workflow_failures_are_not_the_schedules(push):
    rig = Rig(sched(workflow_id='wf1'),
              workflow_runs=[wf_run(1, 'failed', 'manual'), wf_run(2, 'failed', 'test')])
    rig.check(300)
    assert push.rows == []


def test_deleted_workflow_is_reported_then_cleared_when_it_returns(push):
    rig = Rig(sched(workflow_id='gone'))
    rig.check(300)
    assert push.rows == []           # one look could be a failed store read
    rig.check(300)
    assert 'no longer exists' in push.rows[0]['body']
    rig.workflows.add('gone')
    rig.check(300)
    assert push.rows == []


def test_one_shot_that_fired_into_a_deleted_workflow_stays_up(push):
    row = sched(workflow_id='gone', schedule_type='once')
    rig = Rig(row)
    rig.check(300, times=2)
    row.update(enabled=False, next_run=None, last_run='2026-01-06T09:00:00Z')
    rig.check(300)
    assert len(push.rows) == 1
    rig.schedules.clear()
    rig.check(300)
    assert push.rows == []


def test_finished_one_shot_whose_workflow_was_deleted_later_is_silent(push):
    rig = Rig(sched(workflow_id='gone', schedule_type='once', enabled=False,
                    next_run=None, last_run='2026-01-01T09:00:00Z'))
    rig.check(300, times=3)
    assert push.rows == []


def test_undelivered_notice_is_retried(push):
    push.fail = True
    rig = Rig(sched(last_error='boom'))
    rig.check(300)
    assert health_notice.active() == []
    push.fail = False
    rig.check(300)
    assert len(push.rows) == 1


def test_broken_row_is_logged_and_others_still_checked(push, monkeypatch):
    from mc import schedule_alarm
    logged = []
    monkeypatch.setattr(schedule_alarm, '_log', lambda m, **k: logged.append(m))

    def boom(s):
        raise ValueError('bad row')

    rig = Rig(sched(id='bad', next_run=None), sched(last_error='x'), next_fn=boom)
    rig.check(300)
    assert len(push.rows) == 1
    assert logged and 'bad row' in logged[0]
