"""OpenAI's own Codex token count per UTC day, beside what Clayrune recorded
(dac7c0e5), so "is my Codex allowance being used by Clayrune?" is answered by
the Usage report.

READ. `codex app-server` answers `account/usage/read` with daily totals for the
whole account: no model call, no tokens. `refresh` runs after each allowance
poll and reads at most once an hour. It never raises.

OUR SIDE, per UTC day, from two sources that cannot overlap:
  * chats: the session history. Each chat's token counter is a running total,
    so a day gets the RISE between one saved counter and the next. A counter
    that falls started again (a new thread) and counts from zero.
  * other calls: run ledger rows, except chat rows whose chat is in the history
    above. Incognito chats are in the ledger only.
Tokens are everything read (cached included) plus everything written.

The difference is never put down to anyone: the account total also covers other
apps, devices and cloud tasks, and a call Clayrune failed to record.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from mc import run_ledger_store as _runs
from mc import vendor_usage_store as _rows
from mc.core import _log
from mc.run_ledger_unexplained import parse_time

PROVIDER = 'codex'
READ_EVERY_S = 3600
DAYS_SHOWN = 14
# On days with only Clayrune use the two totals were within about 3% (1.6% to
# 6% on single days: a long turn can end just after midnight). A difference is
# listed only past BOTH limits.
TOLERANCE_SHARE = 0.10
TOLERANCE_TOKENS = 5_000_000
GAP_LABEL = 'Not started by Clayrune, or not recorded'

_DAY = re.compile(r'\d{4}-\d{2}-\d{2}')


# ── the read ─────────────────────────────────────────────────────────────────

def parse_result(result: Any) -> Optional[dict[str, int]]:
    """`account/usage/read` result -> {day: tokens}, None when it has no list."""
    buckets = result.get('dailyUsageBuckets') if isinstance(result, dict) else None
    if not isinstance(buckets, list):
        return None
    days = {}
    for b in buckets:
        day, tokens = (b.get('startDate'), b.get('tokens')) if isinstance(b, dict) else (None, None)
        if isinstance(day, str) and _DAY.fullmatch(day[:10]) and type(tokens) is int and tokens >= 0:
            days[day[:10]] = tokens
    return days


def _read_account_usage() -> tuple[Optional[dict[str, int]], str]:
    """(totals, '') or (None, why not). Seam: tests replace this."""
    if 'pytest' in sys.modules:
        return None, 'Codex is not read under tests.'
    from mc import agent_runtime, allowance_probe
    binary = agent_runtime.get_runtime(PROVIDER).resolve_binary()
    if not binary:
        return None, 'Codex is not installed.'
    kwargs = ({'creationflags': agent_runtime._POPEN_FLAGS, 'startupinfo': agent_runtime._STARTUPINFO}
              if sys.platform == 'win32' else {})
    reply = allowance_probe.codex_app_server_call([str(binary)], 'account/usage/read', popen_kwargs=kwargs)
    if reply is None:
        return None, 'Codex did not answer.'
    days = parse_result(reply.get('result'))
    if days is None:
        _log(f"[vendor-usage] codex gave no daily totals: {str(reply.get('error'))[:200]}", flush=True)
        return None, ('Codex gave no daily totals. It may be signed out, signed in with an API key, '
                      'or too old.')
    return days, ''


def refresh(store: Any, *, now: Optional[datetime] = None) -> bool:
    """Read the totals if an hour has passed. True when new ones were stored."""
    now = now or datetime.now(timezone.utc)
    try:
        with store._connection(write=True) as db:
            if not _rows.claim(db, PROVIDER, now, READ_EVERY_S):
                return False
        try:
            days, why = _read_account_usage()
        except Exception as e:
            _log(f'[vendor-usage] codex read failed: {type(e).__name__}: {e}', flush=True)
            days, why = None, 'The Codex read failed.'
        with store._connection(write=True) as db:
            if days is None:
                _rows.fail(db, PROVIDER, why)
                return False
            _rows.save(db, PROVIDER, days, now.isoformat())
        return True
    except Exception as e:
        _log(f'[vendor-usage] daily totals not stored: {type(e).__name__}: {e}', flush=True)
        return False


# ── what Clayrune recorded ───────────────────────────────────────────────────

def _total(row: dict, read: str = 'input_processed_total', written: str = 'output_tokens') -> Optional[int]:
    if row.get(read) is None and row.get(written) is None:
        return None
    return (row.get(read) or 0) + (row.get(written) or 0)


def _day_of(value: Any) -> Optional[str]:
    at = parse_time(value)
    return at.astimezone(timezone.utc).date().isoformat() if at else None


def recorded_by_day(store: Any, *, since_day: str, include_incognito: bool) -> dict[str, dict]:
    """{day: {'chats', 'other', 'without_tokens'}}."""
    out: dict[str, dict] = {}
    seen: dict[str, set] = {}         # day -> chats/calls with no token figure

    def add(day: Optional[str], key: str, tokens: int) -> None:
        if day and day >= since_day:
            out.setdefault(day, {'chats': 0, 'other': 0, 'without_tokens': 0})[key] += tokens

    with store._connection(write=False) as db:
        facts, checkpoints = _rows.chat_history(db, PROVIDER)
        # From one day earlier: a row's day is its end, which can follow its start.
        earlier = (datetime.fromisoformat(since_day) - timedelta(days=1)).date().isoformat()
        runs = _runs.list_runs(db, since=earlier)

    last: dict[str, int] = {}
    for c in checkpoints:
        total = _total(c)
        if total is None:
            continue
        before = last.get(c['session_id'], 0)
        add(_day_of(c['observed_at']), 'chats', total - before if total >= before else total)
        last[c['session_id']] = total
    for f in facts:
        day = _day_of(f['ended_at'] or f['updated_at'])
        total = _total(f)
        if total is None:
            if f['session_id'] not in last and day:
                seen.setdefault(day, set()).add(f['session_id'])
        elif total > last.get(f['session_id'], 0):
            # The fact is ahead of the last checkpoint (or there is none).
            add(day, 'chats', total - last.get(f['session_id'], 0))

    history = {f['session_id'] for f in facts} | {c['session_id'] for c in checkpoints}
    for r in runs:
        if r['provider'] != PROVIDER or not r['uses_model'] or r['status'] == 'not_started' \
                or (r['incognito'] and not include_incognito) \
                or (r['kind'] == 'chat' and r['session_id'] in history):
            continue
        day = _day_of(r['ended_at'] or r['started_at'])
        total = _total(r, 'tokens_in', 'tokens_out')
        if total is None:
            if day:
                seen.setdefault(day, set()).add(r['run_id'])
        else:
            add(day, 'other', total)

    for day, ids in seen.items():
        if day >= since_day:
            out.setdefault(day, {'chats': 0, 'other': 0, 'without_tokens': 0})['without_tokens'] = len(ids)
    return out


# ── the comparison ───────────────────────────────────────────────────────────

def _state(vendor: Optional[int], ours: int) -> str:
    if vendor is None:
        return 'no_figure'
    allowed = max(vendor * TOLERANCE_SHARE, TOLERANCE_TOKENS)
    if vendor - ours > allowed:
        return 'gap'
    return 'more_recorded' if ours - vendor > allowed else 'match'


def comparison(store: Any, *, include_incognito: bool = False,
               now: Optional[datetime] = None) -> dict[str, Any]:
    """The Usage report's payload. `days` is empty until a read has succeeded:
    a missing total is never shown as zero."""
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    wanted = [(today - timedelta(days=n)).isoformat() for n in range(DAYS_SHOWN)]
    with store._connection(write=False) as db:
        state = _rows.read_state(db, PROVIDER) or {}
        theirs = _rows.day_totals(db, PROVIDER, wanted[-1])
    out: dict[str, Any] = {'provider': PROVIDER, 'label': GAP_LABEL, 'read_at': state.get('succeeded_at'),
                           'error': state.get('error'), 'days': []}
    if not out['read_at']:
        return out
    ours = recorded_by_day(store, since_day=wanted[-1], include_incognito=include_incognito)
    for day in wanted:
        mine = ours.get(day, {'chats': 0, 'other': 0, 'without_tokens': 0})
        total = mine['chats'] + mine['other']
        vendor = theirs.get(day)
        out['days'].append({'day': day, 'vendor': vendor, 'clayrune': total, **mine,
                            'difference': None if vendor is None else vendor - total,
                            'state': _state(vendor, total), 'provisional': day == today.isoformat()})
    return out
