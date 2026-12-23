"""What the run ledger tells a person (dac7c0e5): which background calls ran,
and which vendor meter rises no recorded run explains.

Read side of mc/run_ledger_store.py plus the ledger's two chores: `start`
(server startup) and `sample` (each allowance poll). Nothing here starts a
vendor call. Unexplained rises are worked out from the stored readings and runs
on every read, so a run that arrives late still counts.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from mc import run_ledger as _ledger
from mc import run_ledger_chat as _chat
from mc import run_ledger_features as _features
from mc import run_ledger_store as _rows
from mc import run_ledger_unexplained as _unexplained
from mc import vendor_usage_days as _vendor_days
from mc.core import _log
from mc.usage_breakdown_store import UsageBreakdownStore, db_path_for

METERED = ('claude', 'codex')       # vendors whose weekly meter Clayrune can read
RECENT_LIMIT = 60
_CACHE_S = 300.0          # working it out reads every session: about 3 s on 2,000 of them

_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


# ── chores ───────────────────────────────────────────────────────────────────

def start(data_root: Path) -> None:
    """Server startup. Rows the previous server left open have no known end;
    a chat that survived the restart gets a new row from the poll."""
    db_path = db_path_for(data_root)
    try:
        with UsageBreakdownStore(db_path)._connection(write=True) as db:
            left = _rows.close_abandoned(db, alive=())
        if left:
            _log(f'[run-ledger] {left} run(s) of an earlier process ended unseen', flush=True)
    except Exception as e:
        _log(f'[run-ledger] could not close rows of an earlier process: {e}', flush=True)
    _ledger.configure(db_path)
    _ledger.ingest_spool()
    from mc import run_ledger_spawn_watch
    run_ledger_spawn_watch.install()
    _chat.start_polling()


def sample(store: UsageBreakdownStore, codex_detail: Optional[dict]) -> None:
    """After each allowance poll: rows of other processes, the live Codex meter
    value, which `sample_codex` leaves out, and OpenAI's daily totals."""
    _vendor_days.refresh(store)           # hourly at most; never raises
    try:
        _ledger.ingest_spool()
        note_codex_probe(store, codex_detail)
    except Exception as e:
        _log(f'[run-ledger] meter reading not stored: {e}', flush=True)


def note_codex_probe(store: UsageBreakdownStore, detail: Optional[dict]) -> int:
    from mc.usage_breakdown_sampler import CODEX_WINDOWS, _normalize_resets_at
    if not isinstance(detail, dict) or detail.get('source') != 'probe' or not detail.get('sampled_at'):
        return 0
    noted = 0
    with store._connection(write=True) as db:
        for window_kind, key in CODEX_WINDOWS:
            win = detail.get(key)
            util = win.get('utilization') if isinstance(win, dict) else None
            if isinstance(win, dict) and isinstance(util, (int, float)):
                _rows.note_meter(db, provider='codex', window_kind=window_kind, utilization=float(util),
                                 resets_at=_normalize_resets_at(win.get('resets_at')),
                                 seen_at=detail['sampled_at'])
                noted += 1
    return noted


# ── unexplained use ──────────────────────────────────────────────────────────

def _checkpoints(store: UsageBreakdownStore) -> dict[str, dict]:
    lists = {'turn_start': 'turn_starts', 'completion': 'completions', 'sample_tick': 'sample_ticks'}
    out: dict[str, dict] = {}
    for row in store.list_session_checkpoints():
        entry = out.setdefault(row['session_id'], {'baseline': None, 'turn_starts': [],
                                                   'completions': [], 'sample_ticks': []})
        if row['checkpoint_type'] == 'baseline':
            entry['baseline'] = row
        else:
            entry[lists[row['checkpoint_type']]].append(row)
    return out


def recorded_spans(store: UsageBreakdownStore, runs: list[dict],
                   now: datetime) -> dict[str, list[_unexplained.Span]]:
    """When Clayrune's records say a vendor was in use. Chats come from the
    session history (it reaches back before the ledger); everything it does not
    hold comes from the ledger."""
    from mc import usage_breakdown_aggregate as agg
    spans: dict[str, list[_unexplained.Span]] = {}
    facts = {f['session_id']: f for f in store.list_session_facts()}
    checkpoints = _checkpoints(store)
    for sid in set(facts) | set(checkpoints):
        ck, fact = checkpoints.get(sid), facts.get(sid)
        turns, unmeasured = agg._session_evidence(ck, fact)
        mine = [(t['start'], t['end']) for t in turns] + [(a, b or now) for a, b in unmeasured if a]
        if mine:
            spans.setdefault(agg._session_provider(ck, fact) or '', []).extend(mine)
    known = set(facts) | set(checkpoints)
    for run in runs:
        started = _unexplained.parse_time(run['started_at'])
        if not run['uses_model'] or run['session_id'] in known or started is None \
                or run['status'] == 'not_started':
            continue
        ended = _unexplained.parse_time(run['ended_at']) or \
            (now if run['status'] == 'running' else started)
        spans.setdefault(run['provider'], []).append((started, ended))
    return spans


def meter_rows(store: UsageBreakdownStore, provider: str) -> list[dict]:
    rows = [{'at': s['source_observed_at'], 'utilization': s['raw_utilization'], 'resets_at': s['resets_at']}
            for s in store.list_allowance_samples(provider=provider, window_kind='7d', window_scope='all')
            if s['quality'] == 'ok']
    with store._connection(write=False) as db:
        for r in _rows.list_meter(db, provider=provider, window_kind='7d'):
            rows += [{'at': at, 'utilization': r['utilization'], 'resets_at': r['resets_at']}
                     for at in (r['first_seen_at'], r['last_seen_at'])]
    return rows


def unexplained(store: UsageBreakdownStore, *, now: Optional[datetime] = None) -> list[dict]:
    """Every unexplained rise of a weekly meter, newest first."""
    now = now or datetime.now(timezone.utc)
    with store._connection(write=False) as db:
        runs = _rows.list_runs(db)
    spans = recorded_spans(store, runs, now)
    open_ended = [(r['provider'], r['started_at']) for r in runs
                  if r['uses_model'] and r['status'] in ('seen', 'end_unknown')]
    found = []
    for provider in METERED:
        for row in _unexplained.find(meter_rows(store, provider), spans.get(provider, [])):
            # A run whose end nobody saw may have used some of this.
            row['runs_without_end'] = sum(
                1 for vendor, at in open_ended
                if vendor == provider and row['started_at'] <= at <= row['ended_at'])
            found.append({'provider': provider, **row})
    return sorted(found, key=lambda r: r['ended_at'], reverse=True)


def _cached_unexplained(store: UsageBreakdownStore) -> list[dict]:
    key = str(store.db_path)
    with _cache_lock:
        at, rows = _cache.get(key, (0.0, []))
        if at and time.monotonic() - at < _CACHE_S:
            return rows
        rows = unexplained(store)
        _cache[key] = (time.monotonic(), rows)
        return rows


# ── background calls ─────────────────────────────────────────────────────────

def _is_background(run: dict) -> bool:
    """Everything but a turn of a chat a person has open."""
    return run['kind'] != 'chat' or run['feature'] != 'chat'


def _groups(runs: list[dict]) -> list[dict]:
    groups: dict[tuple, dict] = {}
    for run in runs:                      # newest first
        what = 'Incognito run' if run['incognito'] else _features.label(run['feature'])
        g = groups.setdefault((what, run['provider'], bool(run['uses_model'])), {
            'feature': what, 'provider': run['provider'], 'kind': run['kind'],
            'uses_model': bool(run['uses_model']), 'calls': 0, 'failed': 0, 'tokens_in': None,
            'tokens_out': None, 'tokens_unknown': 0, 'last_at': run['started_at'],
            'wrapped': run['source'] == 'wrapped'})
        g['calls'] += run['calls']
        g['failed'] += run['status'] == 'failed'
        if run['tokens_in'] is None and run['tokens_out'] is None:
            g['tokens_unknown'] += run['calls'] if run['uses_model'] and run['status'] != 'not_started' else 0
        for col in ('tokens_in', 'tokens_out'):
            if run[col] is not None:
                g[col] = (g[col] or 0) + run[col]
    return sorted(groups.values(), key=lambda g: (g['uses_model'], (g['tokens_in'] or 0) + (g['tokens_out'] or 0),
                                                  g['calls']), reverse=True)


_RECENT_COLUMNS = ('run_id', 'kind', 'feature', 'provider', 'model', 'project_id', 'session_id', 'cause',
                   'incognito', 'started_at', 'ended_at', 'status', 'exit_code', 'error_type',
                   'tokens_in', 'tokens_out', 'source')


def report(store: UsageBreakdownStore, *, days: int = 7, include_incognito: bool = False) -> dict[str, Any]:
    """The Background calls payload. `include_incognito` is for a person at the
    dashboard; an agent is not told that an incognito run happened."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with store._connection(write=False) as db:
        runs = _rows.list_runs(db, since=since)
        first = db.execute('SELECT MIN(started_at) FROM engine_run').fetchone()[0]
    shown = [r for r in runs if (_is_background(r) or r['incognito'])
             and (include_incognito or not r['incognito'])]
    return {
        'days': days, 'recorded_since': first, 'groups': _groups(shown),
        'recent': [{**{c: r[c] for c in _RECENT_COLUMNS},
                    'feature': 'Incognito run' if r['incognito'] else _features.label(r['feature'])}
                   for r in shown if r['uses_model']][:RECENT_LIMIT],
        'unexplained': [r for r in _cached_unexplained(store) if r['ended_at'] >= since],
        'vendor_days': _vendor_days.comparison(store, include_incognito=include_incognito),
    }
