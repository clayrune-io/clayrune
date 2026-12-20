"""Daily, weekly and cron schedules across a clock change (US Pacific DST).

MEASURED 2026-10-27 on master 63539d71: _compute_next_run attached the offset
in force NOW and added days to it, so the first slot after clocks went back
fired twice (an hour early, then on time) and the first after they went
forward fired an hour late. These tests pin a DST zone, because CI runs in
UTC where none of this shows.

The zone is a hand-written tzinfo with the US rules (second Sunday of March
02:00 -> first Sunday of November 02:00), PEP 495 fold semantics included.
zoneinfo is not usable here: the product venv ships no tzdata, so
ZoneInfo('America/Los_Angeles') raises on Windows.
"""
import sys
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc.blueprints import scheduler_routes as sr  # noqa: E402

STD = timedelta(hours=-8)
DST = timedelta(hours=-7)
HOUR = timedelta(hours=1)


def _nth_sunday(year, month, n):
    d = datetime(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


class USPacific(tzinfo):
    """US Pacific with fold handling, no tzdata needed."""

    def _bounds(self, year):
        # Wall-clock instants (naive) at which DST starts and ends.
        return (_nth_sunday(year, 3, 2).replace(hour=2),
                _nth_sunday(year, 11, 1).replace(hour=2))

    def utcoffset(self, dt):
        start, end = self._bounds(dt.year)
        wall = dt.replace(tzinfo=None)
        if start <= wall < start + HOUR:        # skipped hour: PEP 495 gap
            return STD if dt.fold == 0 else DST
        if end - HOUR <= wall < end:            # repeated hour
            return DST if dt.fold == 0 else STD
        return DST if start + HOUR <= wall < end - HOUR else STD

    def dst(self, dt):
        return self.utcoffset(dt) - STD

    def tzname(self, dt):
        return 'PDT' if self.utcoffset(dt) == DST else 'PST'

    def fromutc(self, dt):
        start, end = self._bounds(dt.year)
        naive = dt.replace(tzinfo=None)
        start_utc, end_utc = start - STD, end - DST
        if start_utc <= naive < end_utc:
            wall = naive + DST
            fold = 0
        else:
            wall = naive + STD
            # Second pass of the repeated hour.
            fold = 1 if end_utc <= naive < end_utc + HOUR else 0
        return wall.replace(tzinfo=self, fold=fold)


@pytest.fixture
def clock(monkeypatch):
    """Pin the zone; return a setter for the scheduler's 'now' (UTC ISO)."""
    monkeypatch.setattr(sr, '_LOCAL_TZ', USPacific())
    state = {}

    def _set(iso):
        state['now'] = datetime.fromisoformat(iso.replace('Z', '+00:00'))
    monkeypatch.setattr(sr, '_now_utc', lambda: state['now'])
    _set('2026-10-27T12:00:00Z')
    return _set


def _fires(clock, sched, start, n):
    """Simulate the loop: fire at each next_run, recompute 25s later."""
    clock(start)
    out = []
    nr = sr._compute_next_run(sched)
    for _ in range(n):
        assert nr, 'next_run went None'
        out.append(nr)
        dt = datetime.fromisoformat(nr.replace('Z', '+00:00'))
        clock((dt + timedelta(seconds=25)).isoformat())
        nr = sr._compute_next_run(sched)
    return out


def test_the_test_zone_is_right():
    tz = USPacific()
    # Fall back 2026-11-01 09:00Z; spring forward 2027-03-14 10:00Z.
    a = datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc).astimezone(tz)
    b = datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc).astimezone(tz)
    assert (a.hour, a.minute, a.fold, a.tzname()) == (1, 30, 0, 'PDT')
    assert (b.hour, b.minute, b.fold, b.tzname()) == (1, 30, 1, 'PST')
    c = datetime(2027, 3, 14, 10, 0, tzinfo=timezone.utc).astimezone(tz)
    assert (c.hour, c.tzname()) == (3, 'PDT')


def test_fall_back_daily_fires_once_per_day(clock):
    got = _fires(clock, {'schedule_type': 'daily', 'time': '09:00'},
                 '2026-10-30T16:00:25Z', 4)
    assert got == ['2026-10-31T16:00:00Z', '2026-11-01T17:00:00Z',
                   '2026-11-02T17:00:00Z', '2026-11-03T17:00:00Z']


def test_fall_back_daily_in_the_small_hours(clock):
    # 02:00 is the instant clocks go back; before the fix it fired at
    # 09:00Z (01:00 PST) and again at 10:00Z.
    got = _fires(clock, {'schedule_type': 'daily', 'time': '02:00'},
                 '2026-10-31T09:00:25Z', 2)
    assert got == ['2026-11-01T10:00:00Z', '2026-11-02T10:00:00Z']


def test_fall_back_repeated_hour_fires_once_at_first_pass(clock):
    got = _fires(clock, {'schedule_type': 'daily', 'time': '01:30'},
                 '2026-10-31T08:30:25Z', 3)
    assert got == ['2026-11-01T08:30:00Z',   # 01:30 PDT, first pass only
                   '2026-11-02T09:30:00Z', '2026-11-03T09:30:00Z']


def test_fall_back_computed_inside_second_pass_skips_to_tomorrow(clock):
    # Server restarts at 01:10 PST (second pass). 01:30 today already ran in
    # the first pass, so the next slot is tomorrow, not 20 minutes away.
    clock('2026-11-01T09:10:00Z')
    nr = sr._compute_next_run({'schedule_type': 'daily', 'time': '01:30'})
    assert nr == '2026-11-02T09:30:00Z'


def test_spring_forward_daily_fires_on_time(clock):
    got = _fires(clock, {'schedule_type': 'daily', 'time': '09:00'},
                 '2027-03-12T17:00:25Z', 3)
    assert got == ['2027-03-13T17:00:00Z', '2027-03-14T16:00:00Z',
                   '2027-03-15T16:00:00Z']


def test_spring_forward_skipped_hour_runs_at_end_of_gap(clock):
    got = _fires(clock, {'schedule_type': 'daily', 'time': '02:30'},
                 '2027-03-13T10:30:25Z', 2)
    assert got == ['2027-03-14T10:00:00Z',   # 03:00 PDT, first valid minute
                   '2027-03-15T09:30:00Z']


def test_weekly_across_fall_back(clock):
    got = _fires(clock, {'schedule_type': 'weekly', 'time': '09:00', 'days': [1]},
                 '2026-10-26T16:00:25Z', 2)
    assert got == ['2026-11-02T17:00:00Z', '2026-11-09T17:00:00Z']
    got = _fires(clock, {'schedule_type': 'weekly', 'time': '04:00', 'days': ['sunday']},
                 '2026-10-25T11:00:25Z', 2)
    assert got == ['2026-11-01T12:00:00Z', '2026-11-08T12:00:00Z']


def test_weekly_across_spring_forward(clock):
    got = _fires(clock, {'schedule_type': 'weekly', 'time': '07:30', 'days': [1]},
                 '2027-03-08T15:30:25Z', 2)
    assert got == ['2027-03-15T14:30:00Z', '2027-03-22T14:30:00Z']


def test_cron_daily_across_both_changes(clock):
    got = _fires(clock, {'schedule_type': 'cron', 'cron_expr': '0 8 * * *'},
                 '2026-10-31T15:00:25Z', 2)
    assert got == ['2026-11-01T16:00:00Z', '2026-11-02T16:00:00Z']
    got = _fires(clock, {'schedule_type': 'cron', 'cron_expr': '0 8 * * *'},
                 '2027-03-13T16:00:25Z', 2)
    assert got == ['2027-03-14T15:00:00Z', '2027-03-15T15:00:00Z']


def test_cron_hourly_skips_the_repeated_hour(clock):
    got = _fires(clock, {'schedule_type': 'cron', 'cron_expr': '0 * * * *'},
                 '2026-11-01T07:00:25Z', 3)
    # 01:00 PDT, then 02:00 PST: 01:00 PST is the same wall time, not re-run.
    assert got == ['2026-11-01T08:00:00Z', '2026-11-01T10:00:00Z',
                   '2026-11-01T11:00:00Z']


def test_cron_in_the_gap_fires_once_at_end_of_gap(clock):
    got = _fires(clock, {'schedule_type': 'cron', 'cron_expr': '*/20 * * * *'},
                 '2027-03-14T09:40:25Z', 3)
    # 02:00, 02:20, 02:40 do not exist; they collapse into one 03:00 fire.
    assert got == ['2027-03-14T10:00:00Z', '2027-03-14T10:20:00Z',
                   '2027-03-14T10:40:00Z']


def test_no_change_outside_dst_windows(clock):
    got = _fires(clock, {'schedule_type': 'daily', 'time': '09:00'},
                 '2026-12-01T17:00:25Z', 2)
    assert got == ['2026-12-02T17:00:00Z', '2026-12-03T17:00:00Z']


def test_reconcile_corrects_future_rows_stored_with_old_offset(clock):
    # The three rows found live 2026-10-27, stored by the old code.
    clock('2026-10-27T12:00:00Z')
    rows = [
        {'id': 'sun0400', 'schedule_type': 'weekly', 'time': '04:00',
         'days': ['sunday'], 'next_run': '2026-11-01T11:00:00Z'},
        {'id': 'mon0730', 'schedule_type': 'weekly', 'time': '07:30',
         'days': [1], 'next_run': '2026-11-02T14:30:00Z'},
        {'id': 'cron0930', 'schedule_type': 'cron', 'cron_expr': '30 9 * * 1',
         'next_run': '2026-11-02T16:30:00Z'},
        # Already right: untouched.
        {'id': 'daily0900', 'schedule_type': 'daily', 'time': '09:00',
         'next_run': '2026-10-27T16:00:00Z'},
        # In the past = a missed fire; must still catch up, so untouched.
        {'id': 'missed', 'schedule_type': 'daily', 'time': '04:00',
         'next_run': '2026-10-27T11:00:00Z'},
        # Interval and once rows are UTC durations; never touched.
        {'id': 'iv', 'schedule_type': 'interval', 'interval_minutes': 60,
         'next_run': '2026-11-01T11:00:00Z'},
        {'id': 'off', 'enabled': False, 'schedule_type': 'daily', 'time': '04:00',
         'next_run': '2026-11-01T11:00:00Z'},
    ]
    changed = sr._reconcile_wall_clock_rows(rows)
    by_id = {r['id']: r['next_run'] for r in rows}
    assert sorted(changed) == ['cron0930', 'mon0730', 'sun0400']
    assert by_id['sun0400'] == '2026-11-01T12:00:00Z'
    assert by_id['mon0730'] == '2026-11-02T15:30:00Z'
    assert by_id['cron0930'] == '2026-11-02T17:30:00Z'
    assert by_id['daily0900'] == '2026-10-27T16:00:00Z'
    assert by_id['missed'] == '2026-10-27T11:00:00Z'
    assert by_id['iv'] == '2026-11-01T11:00:00Z'
    assert by_id['off'] == '2026-11-01T11:00:00Z'
    # Idempotent.
    assert sr._reconcile_wall_clock_rows(rows) == []


def test_host_zone_path_round_trips_without_tzdata(monkeypatch):
    # _LOCAL_TZ=None is production: the host's own zone, no tzdata. Whatever
    # zone CI has, a plain wall time must round-trip.
    monkeypatch.setattr(sr, '_LOCAL_TZ', None)
    wall = datetime(2026, 12, 1, 9, 0)
    assert sr._utc_to_wall(sr._wall_to_utc(wall)) == wall
