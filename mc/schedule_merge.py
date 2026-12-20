"""What a run writes back to the schedules list (review of 2026-11-16, OS2).

The timer and Run now load the list, start the run, which takes seconds, and
then record the result. Saving the loaded list undid whatever somebody did in
between: a new schedule vanished, an edit was put back, a deleted row returned.
So the caller keeps the rows as it loaded them, and only what the run itself
changed is put onto the rows that are in the file now.

Pure: no I/O, no lock. The caller is steward_role_writes.save_runtime_schedules.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

_TIMING = {'once': ('run_at',), 'daily': ('time', 'days'), 'weekly': ('time', 'days'),
           'interval': ('interval_minutes',), 'cron': ('cron_expr',)}


def _timing(row: dict) -> list:
    kind = row.get('schedule_type', 'once')
    return [kind, *(row.get(key) or None for key in _TIMING.get(kind, ()))]


def _value(row: dict, key: str):
    # The timer reads a row without `enabled` as switched on.
    return row.get(key, True if key == 'enabled' else None)


def _merge_row(current: dict, loaded: dict, after: dict) -> tuple[dict, bool]:
    """(the row to save, whether somebody gave it a new time to run)."""
    changed = {key for key in loaded.keys() | after.keys()
               if (key in loaded) != (key in after) or loaded.get(key) != after.get(key)}
    row = dict(current)
    moved = _timing(current) != _timing(loaded)
    if 'next_run' in changed and moved:
        # A new time keeps its own next_run. An interval counts from this run:
        # the edit counted from the run before it, and would fire again at once.
        changed.discard('next_run')
        if row.get('next_run') and row.get('schedule_type') == 'interval':
            row['next_run'] = (datetime.now(timezone.utc) + timedelta(
                minutes=row.get('interval_minutes') or 60)).isoformat().replace('+00:00', 'Z')
    moved = moved and bool(row.get('next_run'))
    if moved:
        changed.discard('enabled')  # a one-shot with a new time is not used up
    for key in changed:
        # Every edit recomputes next_run, also one that leaves the timing
        # alone, so a different next_run by itself is nobody's choice.
        if key != 'next_run' and _value(current, key) != _value(loaded, key):
            continue
        if key in after:
            row[key] = after[key]
        else:
            row.pop(key, None)
    return row, moved


def merge_run(current: list[dict], loaded: list[dict], after: list[dict],
              used_up=(), untouched=()) -> list[dict]:
    """`current` with the changes a run made between `loaded` and `after`.

    A row that is gone from `current` stays gone and a new one stays. Ids in
    `used_up` are fired one-shots to drop: kept only if somebody has given them
    a new time, or no longer wants them deleted. Ids in `untouched` (steward
    roles) are returned as they are in `current`.
    """
    before = {row.get('id'): row for row in loaded}
    now = {row.get('id'): row for row in after}
    merged = []
    for row in current:
        sid = row.get('id')
        if sid in before and sid in now and sid not in untouched:
            row, moved = _merge_row(row, before[sid], now[sid])
            if sid in used_up and not moved and row.get('delete_after_run'):
                continue
        merged.append(row)
    return merged
