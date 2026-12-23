"""Vendor meter rises that Clayrune's own records do not account for (dac7c0e5).

A vendor's weekly meter is one number for the whole account: the desktop app,
the phone, another computer and a cloud task all move it, and so does anything
Clayrune started and failed to record. This module compares the meter with the
recorded activity and reports the difference. It never says who caused it: the
label is always "not started by Clayrune, or not recorded".

Method, per vendor, over readings of one meter window sorted by time:
  1. Readings are split where the vendor reset the window. Inside a window the
     meter only rises, so a lower late reading (an old rollout file) is ignored.
  2. The time between two readings is compared with the recorded spans that
     touch it. Spans of concurrent runs ADD UP (session-minutes), because two
     chats burn twice as fast as one.
  3. A rise is allowed for whatever the recorded minutes could have used at the
     FASTEST pace ever recorded for that vendor, plus one point of rounding.
     A plain "no run overlaps the interval" test is not enough: the reading
     that ends a gap is usually produced by a run, so the last few minutes of
     almost every gap are covered (2026-12-22: 4 covered minutes of 875).
  4. What is left over, from `MIN_POINTS` up, is one finding.

Pure: takes rows, returns rows. The store and the vendors are the caller's.
"""
from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Sequence

LABEL = 'Not started by Clayrune, or not recorded'
MIN_POINTS = 3.0          # meters are whole numbers; 1 or 2 points is rounding and lag
ROUNDING_POINTS = 1.0
_PACE_MIN_MINUTES = 30.0  # one pace measurement needs this much recorded work
_COVERED_FRACTION = 0.9   # and this much of its wall time covered
_RESET_TOLERANCE = timedelta(hours=1)
_LAG = timedelta(minutes=2)  # the meter can move this long after a run ended

Span = tuple[datetime, datetime]


def parse_time(value: object) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        when = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


class Reading:
    __slots__ = ('at', 'points', 'resets_at')

    def __init__(self, at: datetime, points: float, resets_at: Optional[datetime]):
        self.at, self.points, self.resets_at = at, points, resets_at


def windows(rows: Iterable[dict]) -> list[list[Reading]]:
    """Readings grouped per vendor window, each group non-decreasing. Every row
    needs `at`, `utilization` and `resets_at`."""
    readings = []
    for row in rows:
        at = parse_time(row.get('at'))
        points = row.get('utilization')
        if at is None or not isinstance(points, (int, float)) or not 0 <= points <= 100:
            continue
        readings.append(Reading(at, float(points), parse_time(row.get('resets_at'))))
    readings.sort(key=lambda r: r.at)
    groups: list[list[Reading]] = []
    for reading in readings:
        last = groups[-1][-1] if groups else None
        if last is None or _new_window(last, reading):
            groups.append([reading])
        elif reading.points >= last.points:
            groups[-1].append(reading)
        # else: an out-of-date reading of the same window
    return groups


def _new_window(last: Reading, reading: Reading) -> bool:
    if last.resets_at and reading.resets_at:
        if reading.resets_at < last.resets_at - _RESET_TOLERANCE:
            return False      # a stale file describing the previous window
        return reading.resets_at > last.resets_at + _RESET_TOLERANCE
    return reading.points < last.points


class Activity:
    """Recorded spans of one vendor; answers "how many run-minutes in [a, b]"."""

    def __init__(self, spans: Iterable[Span]):
        events: list[tuple[datetime, int]] = []
        for start, end in spans:
            end = end + _LAG
            if end > start:
                events.append((start, 1))
                events.append((end, -1))
        events.sort(key=lambda e: e[0])
        self._times: list[datetime] = []
        self._run: list[float] = []      # run-minutes before times[i]
        self._wall: list[float] = []     # minutes with at least one run before times[i]
        self._level: list[int] = []      # runs open right after times[i]
        run = wall = 0.0
        level = 0
        for at, step in events:
            if self._times:
                gap = (at - self._times[-1]).total_seconds() / 60
                run += gap * level
                wall += gap if level else 0.0
            level += step
            self._times.append(at)
            self._run.append(run)
            self._wall.append(wall)
            self._level.append(level)

    def _until(self, at: datetime) -> tuple[float, float]:
        i = bisect_left(self._times, at) - 1
        if i < 0:
            return 0.0, 0.0
        gap = (at - self._times[i]).total_seconds() / 60
        level = self._level[i]
        return self._run[i] + gap * level, self._wall[i] + (gap if level else 0.0)

    def minutes(self, a: datetime, b: datetime) -> tuple[float, float]:
        """(run-minutes, covered wall minutes) inside [a, b]."""
        run_a, wall_a = self._until(a)
        run_b, wall_b = self._until(b)
        return run_b - run_a, wall_b - wall_a


def fastest_pace(groups: Sequence[Sequence[Reading]], activity: Activity) -> Optional[float]:
    """Points per run-minute at the fastest recorded pace, or None when no
    stretch of recorded work is long enough to measure one."""
    best: Optional[float] = None
    for group in groups:
        start: Optional[Reading] = None
        for prev, cur in zip(group, group[1:]):
            wall = (cur.at - prev.at).total_seconds() / 60
            _, covered = activity.minutes(prev.at, cur.at)
            if wall <= 0 or covered < wall * _COVERED_FRACTION:
                start = None
                continue
            start = start or prev
            run, _ = activity.minutes(start.at, cur.at)
            if run >= _PACE_MIN_MINUTES:
                pace = (cur.points - start.points) / run
                best = pace if best is None else max(best, pace)
                start = None
    return best


def find(rows: Iterable[dict], spans: Iterable[Span], *,
         min_points: float = MIN_POINTS) -> list[dict]:
    """One row per unexplained rise, oldest first."""
    groups = windows(rows)
    activity = Activity(spans)
    pace = fastest_pace(groups, activity)
    found: list[dict] = []
    for group in groups:
        # Neighbouring readings with no recorded work between them are one
        # stretch: a slow leak must not hide in one-point steps.
        a = group[0]
        for i in range(1, len(group)):
            b = group[i]
            run, _ = activity.minutes(a.at, b.at)
            nxt = group[i + 1] if i + 1 < len(group) else None
            if run == 0 and nxt is not None and activity.minutes(b.at, nxt.at)[0] == 0:
                continue
            _judge(found, a, b, activity, pace, min_points)
            a = b
    return found


def _judge(found: list[dict], a: Reading, b: Reading, activity: Activity,
           pace: Optional[float], min_points: float) -> None:
    rise = b.points - a.points
    if rise < min_points:
        return
    run, covered = activity.minutes(a.at, b.at)
    wall = (b.at - a.at).total_seconds() / 60
    if pace is None:
        # Nothing to measure a pace from: only a stretch that is almost
        # entirely without a recorded run can be called unexplained.
        if covered > wall * (1 - _COVERED_FRACTION):
            return
        possible = 0.0
    else:
        possible = pace * run + (ROUNDING_POINTS if run else 0.0)
    missing = rise - possible
    if missing < min_points:
        return
    found.append({
        'started_at': a.at.isoformat(), 'ended_at': b.at.isoformat(),
        'from_points': a.points, 'to_points': b.points, 'rise_points': rise,
        'recorded_minutes': round(covered, 1), 'interval_minutes': round(wall, 1),
        'recorded_could_use': round(min(possible, rise), 1),
        'unexplained_points': round(missing, 1), 'label': LABEL,
    })
