"""Last stored Claude weekly reading, for display only.

Claude's percentage arrives only while a Claude chat runs and counts as fresh
for 15 minutes, so the bottom bar vanished whenever Claude sat idle or the
server restarted. The sampler already stores every reading; this hands the
newest one back marked `stale`. Dispatch and pacing keep reading fresh values
only (`provider_allowance`, `engine_pace_dispatch`) and never see this one.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mc.core import _log
from mc.usage_breakdown_store import UsageBreakdownStore


def last_claude_weekly(store: UsageBreakdownStore, now: datetime | None = None) -> dict | None:
    """The newest reading of the current weekly window, or None once it reset."""
    now = now or datetime.now(timezone.utc)
    rows = store.list_allowance_samples(provider='claude', window_kind='7d', window_scope='all',
                                        since=(now - timedelta(days=7)).isoformat())
    if not rows:
        return None
    row = rows[-1]
    if row['raw_utilization'] is None or not row['resets_at']:
        return None
    if datetime.fromisoformat(row['resets_at']) <= now:
        return None
    return {'utilization': row['raw_utilization'], 'resets_at': row['resets_at'],
            'sampled_at': row['source_observed_at'], 'source': row['source_version'],
            'stale': True}


def fill_missing_claude(weekly: dict[str, dict], store: UsageBreakdownStore) -> None:
    """Add the last reading when there is no fresh one. A failed read is logged
    and leaves the bar out, as before."""
    if 'claude' in weekly:
        return
    try:
        last = last_claude_weekly(store)
    except Exception as e:
        _log(f"[usage] last Claude reading unavailable: {e}", flush=True)
        return
    if last:
        # Claude first, the order a fresh reading gives.
        rest = dict(weekly)
        weekly.clear()
        weekly.update({'claude': last, **rest})
