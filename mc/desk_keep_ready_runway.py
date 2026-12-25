"""How far ahead a campaign's calendar is filled, and where the next posts go
(MC-1301 unit 4; docs/desk_v1/FIRE_AND_FORGET_PLAN.md).

Arithmetic over the stored Desk only. Nothing here writes, sends or calls out.

Days are whole days in the install's timezone, counted from today (0). A day has
ROOM for one more post when the campaign's cadence allows it: far enough from the
neighbouring posts (`step`), and no 7-day stretch holding it goes over the posts
per week. `days_ready` is the day of the last dated post before the first day
with room, so a gap the cadence could still fill ends the count.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from mc import desk as _desk
from mc import desk_post_ledger
from mc.desk_schedule_rule import _zone

HORIZON = 7                       # days of dated posts a campaign should have ahead
DEFAULT_TIME = time(10, 0)        # when the campaign has no dated post to copy the hour from
# A post in one of these can still go out. Sent, failed, skipped and archived cannot.
LIVE_STATES = ('planned', 'drafting', 'needs_review', 'blocked', 'held', 'approved', 'scheduled', 'sending')
COVERED_STATES = ('approved', 'scheduled', 'sending')
_SCAN = 400                       # days searched for an open one; far past any campaign term


def when(value) -> datetime | None:
    if not value:
        return None
    try:
        at = _desk._parse_dt(str(value))
    except (ValueError, TypeError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def live_posts(store: dict, campaign_id: str):
    """(piece, version, time or None) for every version of the campaign that can still go out."""
    for piece in (store.get('pieces') or {}).values():
        if piece.get('campaign_id') != campaign_id or piece.get('archive'):
            continue
        for ver in piece.get('versions') or []:
            if ver.get('deleted') or ver.get('state') not in LIVE_STATES:
                continue
            yield piece, ver, when(ver.get('scheduled_at') or piece.get('planned_at'))


def ledger_rows(store: dict, campaign_id: str) -> list:
    return [row for row in desk_post_ledger.accounted_posts(store.get('ledger') or [])
            if row.get('campaign_id') == campaign_id]


class Calendar:
    """One campaign's cadence and dated posts, as day offsets from today."""

    def __init__(self, per_week: int, min_gap_h: float, now: datetime):
        self.zone = _zone()
        self.now = now
        self.today: date = now.astimezone(self.zone).date()
        self.per_week = per_week
        gap_days = -int(-(min_gap_h or 0) // 24)
        self.step = max(1, 7 // per_week, gap_days)

    def offset(self, at: datetime) -> int:
        return (at.astimezone(self.zone).date() - self.today).days

    def day(self, value) -> int | None:
        """The offset of a stored date or date-time (plan end, term start)."""
        if not value:
            return None
        text = str(value).strip()
        try:
            if len(text) <= 10:
                return (date.fromisoformat(text) - self.today).days
        except ValueError:
            return None
        at = when(text)
        return None if at is None else self.offset(at)

    def has_room(self, day: int, days: list) -> bool:
        if any(abs(day - other) < self.step for other in days):
            return False
        return all(sum(start <= other <= start + 6 for other in days) < self.per_week
                   for start in range(day - 6, day + 1))

    def next_open(self, days: list, first: int = 1, last: int = _SCAN) -> int | None:
        return next((d for d in range(max(1, first), min(last, _SCAN) + 1) if self.has_room(d, days)), None)

    def days_ready(self, days: list) -> int:
        room = self.next_open(days)
        ahead = [d for d in days if 0 <= d and (room is None or d < room)]
        return max(ahead) if ahead else 0

    def slots(self, days: list, *, target: int, first: int = 1, last: int | None = None,
              limit: int = 14) -> list[int]:
        """The days to draft for, earliest first, until `days_ready` reaches `target`."""
        taken, out = list(days), []
        end = _SCAN if last is None else last
        while len(out) < limit and self.days_ready(taken) < target:
            day = self.next_open(taken, first, end)
            if day is None:
                break
            out.append(day)
            taken.append(day)
        return out

    def at(self, day: int, clock: time) -> datetime:
        local = datetime.combine(self.today + timedelta(days=day), clock, tzinfo=self.zone)
        return local.astimezone(timezone.utc)
