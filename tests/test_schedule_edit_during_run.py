"""OS2 (review of 2026-11-16): the timer and Run now loaded the schedules list,
started the run and saved the list they had loaded, so whatever somebody did
while the run was starting was undone."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_scheduler_routes import (  # noqa: F401  (ctx is a pytest fixture)
    ctx, _OneShotStop, _seed_schedules)  # pyright: ignore

PAST = '2020-01-01T00:00:00Z'


def _at(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat().replace('+00:00', 'Z')


def _when(z):
    return datetime.fromisoformat(z.replace('Z', '+00:00'))


def _row(sid, **over):
    return {'id': sid, 'project_id': 'p1', 'task': 'old task', 'enabled': True,
            'schedule_type': 'interval', 'interval_minutes': 60, 'time': '09:00', 'days': [],
            'run_at': '', 'cron_expr': '', 'delete_after_run': False,
            'last_run': _at(minutes=-61), 'next_run': _at(minutes=30), **over}


def _run(ctx, monkeypatch, how, during, fail=False):
    """Start s1 the given way, let `during` act while it starts, return the rows."""
    def dispatch(*args, **kwargs):
        with ctx.sr_app.test_client() as other:
            during(other)
        if fail:
            raise RuntimeError('boom')
        return 'sess'
    ctx.sr_app = ctx.client.application
    monkeypatch.setattr(ctx.sr, '_dispatch_agent_internal', dispatch)
    if how == 'timer':
        from mc import state
        monkeypatch.setitem(state.CONFIG, 'scheduler_paused', False)
        monkeypatch.setattr(ctx.sr, '_scheduler_stop', _OneShotStop())
        ctx.sr._scheduler_loop()
    else:
        assert ctx.client.post('/api/schedule/s1/run-now').status_code == (500 if fail else 200)
    return {r['id']: r for r in json.loads(ctx.sched_path.read_text(encoding='utf-8'))}


def _put(sid, **body):
    def act(client):
        assert client.put(f'/api/schedules/{sid}', json=body).status_code == 200
    return act


both = pytest.mark.parametrize('how', ['timer', 'run now'])
either = pytest.mark.parametrize('sid', ['s1', 's2'])


def _seed(ctx, **s1):
    _seed_schedules(ctx, [_row('s1', **{'next_run': PAST, **s1}), _row('s2')])


@both
def test_a_schedule_added_while_a_run_starts_stays(ctx, monkeypatch, how):
    _seed(ctx)
    made = []

    def add(client):
        r = client.post('/api/schedules', json={'project_id': 'p1', 'task': 'new',
                                                'schedule_type': 'daily', 'time': '03:00'})
        assert r.status_code == 201
        made.append(r.get_json()['id'])
    rows = _run(ctx, monkeypatch, how, add)
    assert list(rows) == ['s1', 's2', made[0]]
    assert _when(rows['s1']['last_run']) > _when(_at(minutes=-1))


@both
@either
def test_an_edit_while_a_run_starts_stays(ctx, monkeypatch, how, sid):
    _seed(ctx)
    rows = _run(ctx, monkeypatch, how, _put(sid, task='new task'))
    assert rows[sid]['task'] == 'new task'
    assert _when(rows['s1']['last_run']) > _when(_at(minutes=-1))


@both
@either
def test_a_schedule_switched_off_while_a_run_starts_stays_off(ctx, monkeypatch, how, sid):
    _seed(ctx)
    rows = _run(ctx, monkeypatch, how, _put(sid, enabled=False))
    assert rows[sid]['enabled'] is False


@both
@either
def test_a_schedule_deleted_while_a_run_starts_stays_gone(ctx, monkeypatch, how, sid):
    _seed(ctx)

    def delete(client):
        assert client.delete(f'/api/schedules/{sid}').status_code == 200
    assert sid not in _run(ctx, monkeypatch, how, delete)


@pytest.mark.parametrize('fail', [False, True])
def test_an_edit_of_the_text_does_not_make_the_run_fire_again(ctx, monkeypatch, fail):
    """Every PUT recomputes next_run. For an interval row that is five seconds
    from now while its run is starting, so it must not win over the run's."""
    _seed(ctx)
    row = _run(ctx, monkeypatch, 'timer', _put('s1', task='new task'), fail)['s1']
    assert row['task'] == 'new task'
    assert _when(row['next_run']) > _when(_at(minutes=59))
    assert row.get('last_error') == ('boom' if fail else None)


@pytest.mark.parametrize('fail', [False, True])
def test_a_new_interval_counts_from_this_run(ctx, monkeypatch, fail):
    _seed(ctx)
    row = _run(ctx, monkeypatch, 'timer', _put('s1', interval_minutes=20), fail)['s1']
    assert row['interval_minutes'] == 20
    assert _when(_at(minutes=19)) < _when(row['next_run']) < _when(_at(minutes=21))


def test_a_new_time_keeps_its_own_next_run(ctx, monkeypatch):
    _seed(ctx, schedule_type='daily')
    seen = []

    def edit(client):
        r = client.put('/api/schedules/s1', json={'time': '04:17'})
        seen.append(r.get_json()['next_run'])
    row = _run(ctx, monkeypatch, 'timer', edit)['s1']
    assert (row['time'], row['next_run']) == ('04:17', seen[0])


@pytest.mark.parametrize('delete_after', [False, True])
def test_a_one_shot_given_a_new_time_while_it_fires_will_run_again(ctx, monkeypatch, delete_after):
    _seed(ctx, schedule_type='once', run_at=PAST, delete_after_run=delete_after)
    later = _at(hours=5)
    row = _run(ctx, monkeypatch, 'timer', _put('s1', run_at=later))['s1']
    assert row['enabled'] is True and row['next_run'] == later


def test_a_fired_one_shot_still_goes_when_only_its_text_was_edited(ctx, monkeypatch):
    _seed(ctx, schedule_type='once', run_at=PAST, delete_after_run=True)
    assert list(_run(ctx, monkeypatch, 'timer', _put('s1', task='new task'))) == ['s2']


def test_a_fired_one_shot_somebody_wants_to_keep_is_parked(ctx, monkeypatch):
    _seed(ctx, schedule_type='once', run_at=PAST, delete_after_run=True)
    row = _run(ctx, monkeypatch, 'timer', _put('s1', delete_after_run=False))['s1']
    assert row['enabled'] is False and row['next_run'] is None and row['last_run']


@both
def test_without_an_edit_the_run_records_what_it_did_before(ctx, monkeypatch, how):
    _seed(ctx, last_error='old', last_error_at=PAST)
    rows = _run(ctx, monkeypatch, how, lambda client: None)
    assert 'last_error' not in rows['s1'] and 'last_error_at' not in rows['s1']
    assert (rows['s1']['next_run'] == PAST) is (how == 'run now')
    assert rows['s2']['next_run'] > _at() and rows['s2']['task'] == 'old task'
