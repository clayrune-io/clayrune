"""Tell the person, once per campaign, that drafted posts are waiting and the
approved ones are running out (MC-1301 unit 4).

Raised for a running campaign, with "Keep 7 days of posts ready" on or off (the
switch governs drafting, not this), when posts wait for review AND the posts that will go out without another tap (approved, or
covered by the campaign's Autopilot grant) fill less than 7 days ahead.

It never repeats `mc.desk_due_notice`: that one speaks about a post whose date
has passed or that did not go out; this one counts only posts still ahead. Like
it, the set is derived from the stored Desk each pass, one notice per standing
condition on `mc.health_notice`, taken down when the condition ends. Read-only.
"""
from __future__ import annotations

from datetime import datetime, timezone

from mc import desk as _desk
from mc import desk_autopilot as _autopilot
from mc import desk_keep_ready_runway as _runway
from mc import health_notice
from mc.core import _log

PREFIX = 'desk-runway:'


def _goes_out(ver: dict, grant: dict | None) -> bool:
    """True when this post needs no further tap to be released."""
    if ver.get('state') in _runway.COVERED_STATES:
        return True
    if grant is None or ver.get('state') not in _autopilot.GRANT_STATES or ver.get('autopilot_review'):
        return False
    marked = grant['autopilot']
    return (ver.get('id') not in (marked.get('excluded_versions') or [])
            and (ver.get('autopilot_deferred') or {}).get('activation') != grant.get('at'))


def _standing(store: dict, camp: dict, now: datetime) -> tuple[list, int] | None:
    """(ids of the posts waiting, days of released posts) when the notice is due."""
    bounds = _autopilot.live_bounds(camp)
    cadence = bounds['cadence'] or {}
    per_week = cadence.get('per_week')
    if type(per_week) is not int or per_week < 1:
        return None
    grant = _autopilot.grant(camp)
    if grant is not None and not _autopilot._valid_grant(camp, grant):
        grant = None
    cal = _runway.Calendar(per_week, cadence.get('min_gap_h') or 0, now)
    released, waiting = [], []
    for _, ver, at in _runway.live_posts(store, camp['id']):
        if at is not None and at < now:
            continue                     # the due notice's business
        if _goes_out(ver, grant):
            if at is not None:
                released.append(cal.offset(at))
        elif ver.get('state') == 'needs_review':
            waiting.append((at or now, ver['id']))
    released += [cal.offset(at) for row in _runway.ledger_rows(store, camp['id'])
                 if (at := _runway.when(row.get('published_at'))) is not None]
    days = cal.days_ready(released)
    if not waiting or days >= _runway.HORIZON:
        return None
    return [vid for _, vid in sorted(waiting)], days


def check(now: datetime | None = None) -> None:
    """One pass: raise what is new, clear what is over."""
    if _desk.STORE_PATH is None:
        return
    now = now or datetime.now(timezone.utc)
    with _desk._store_lock:
        # Strict: an unreadable store must not look like "nothing is waiting".
        store = _desk._read_store(strict=True)
    rows: dict = {}
    for cid, camp in (store.get('campaigns') or {}).items():
        if camp.get('state') != 'running' or _autopilot._end_refusal(camp, now):
            continue
        try:
            found = _standing(store, camp, now)
        except Exception as e:
            _log(f'[desk_keep_ready] could not check the runway of {cid}: {type(e).__name__}: {e}', flush=True)
            continue
        if found:
            rows[PREFIX + cid] = (camp, *found)
    for key in health_notice.keys(PREFIX):
        if key not in rows:
            health_notice.clear(key)
    for key, (camp, waiting, days) in rows.items():
        name = ' '.join(str(camp.get('title') or (camp.get('plan') or {}).get('title') or 'A campaign').split())[:60]
        count = f'{len(waiting)} {"post is" if len(waiting) == 1 else "posts are"} waiting for review'
        ready = f'approved posts cover {days} {"day" if days == 1 else "days"}'
        project_id = str(camp.get('project_id') or '')
        # `from` keeps this link unlike a due-post notice's, so clearing one leaves the other.
        url = f'/?desk_post={waiting[0]}&from=runway' + (f'&project={project_id}' if project_id else '')
        health_notice.raise_notice(key, f'Review posts for "{name}"', f'{count}; {ready}.',
                                   project_id=project_id, url=url, alarm=False)
