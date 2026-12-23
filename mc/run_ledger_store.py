"""Tables and queries of the run ledger (dac7c0e5, "nothing runs untracked").

Lives inside `data/usage_breakdown.sqlite` (schema v8), next to the facts it is
compared with. It is NOT `session_fact`: that table holds one row per chat and
feeds rankings and calibration; a text call, a login check or an image job has
no chat, and would skew both.

  engine_run     one row per call, written when the call STARTS. `ended_at`
                 NULL = still running, or its end was never seen (then `status`
                 is 'end_unknown'). Token columns are NULL when unknown; a call
                 that cannot use a model has `uses_model` 0.
  meter_reading  vendor meter values that `allowance_sample` refuses (live
                 Codex app-server reads have no event time, and would disturb
                 calibration). A flat meter is ONE row with a moving
                 `last_seen_at`.

Nothing here may hold a prompt, a title, an argument list or an answer. A row
with `incognito` 1 also has no project, session, cause or model
(`run_ledger.py` strips them before the row is built, and `clean` again here).
"""
from __future__ import annotations

import sqlite3
from typing import Any, Iterable, Optional

ENGINE_RUN_SQL = (
    'CREATE TABLE engine_run ('
    ' run_id TEXT PRIMARY KEY,'
    ' kind TEXT NOT NULL,'            # chat | text | media | check | other
    ' feature TEXT NOT NULL,'
    ' provider TEXT NOT NULL,'
    ' model TEXT,'
    ' project_id TEXT,'
    ' session_id TEXT,'
    ' cause TEXT,'                    # e.g. "schedule:ab12", "session:cd34", "request:/api/..."
    ' incognito INTEGER NOT NULL DEFAULT 0,'
    ' housekeeping INTEGER NOT NULL DEFAULT 0,'
    ' uses_model INTEGER NOT NULL DEFAULT 1,'
    ' calls INTEGER NOT NULL DEFAULT 1,'
    ' started_at TEXT NOT NULL,'
    ' ended_at TEXT,'
    ' status TEXT NOT NULL,'          # running | ok | failed | end_unknown | seen
    ' exit_code INTEGER,'
    ' error_type TEXT,'
    ' tokens_in INTEGER,'
    ' tokens_out INTEGER,'
    ' owner_pid INTEGER,'
    ' source TEXT NOT NULL'           # wrapped | spawn_watch
    ')'
)
ENGINE_RUN_INDEX_SQL = 'CREATE INDEX idx_engine_run_started ON engine_run(started_at)'
METER_READING_SQL = (
    'CREATE TABLE meter_reading ('
    ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
    ' provider TEXT NOT NULL,'
    ' window_kind TEXT NOT NULL,'
    ' utilization REAL NOT NULL,'
    ' resets_at TEXT,'
    ' first_seen_at TEXT NOT NULL,'
    ' last_seen_at TEXT NOT NULL'
    ')'
)
METER_READING_INDEX_SQL = (
    'CREATE INDEX idx_meter_reading_window '
    'ON meter_reading(provider, window_kind, last_seen_at)')

TABLES = {'engine_run', 'meter_reading'}

COLUMNS = ('run_id', 'kind', 'feature', 'provider', 'model', 'project_id', 'session_id',
           'cause', 'incognito', 'housekeeping', 'uses_model', 'calls', 'started_at',
           'ended_at', 'status', 'exit_code', 'error_type', 'tokens_in', 'tokens_out',
           'owner_pid', 'source')
_END_COLUMNS = ('ended_at', 'status', 'exit_code', 'error_type', 'tokens_in', 'tokens_out',
                'model')
_PRIVATE_COLUMNS = ('project_id', 'session_id', 'cause', 'model', 'error_type')


def create_tables(db: sqlite3.Connection) -> None:
    db.execute(ENGINE_RUN_SQL)
    db.execute(ENGINE_RUN_INDEX_SQL)
    db.execute(METER_READING_SQL)
    db.execute(METER_READING_INDEX_SQL)


def clean(row: dict) -> dict:
    """The row as it may be stored: known columns only, and nothing that could
    identify an incognito run."""
    out = {c: row.get(c) for c in COLUMNS}
    out['incognito'] = 1 if out['incognito'] else 0
    out['housekeeping'] = 1 if out['housekeeping'] else 0
    out['uses_model'] = 0 if out['uses_model'] in (0, False) else 1
    out['calls'] = out['calls'] or 1
    out['source'] = out['source'] or 'wrapped'
    out['status'] = out['status'] or 'running'
    if out['incognito']:
        for c in _PRIVATE_COLUMNS:
            out[c] = None
        out['feature'] = 'incognito run'
    return out


def insert_run(db: sqlite3.Connection, row: dict) -> None:
    row = clean(row)
    db.execute(f"INSERT OR IGNORE INTO engine_run ({', '.join(COLUMNS)}) "
               f"VALUES ({', '.join(':' + c for c in COLUMNS)})", row)


def end_run(db: sqlite3.Connection, run_id: str, fields: dict) -> None:
    """Close a row once. A later writer (process watcher after the turn's own
    end) never overwrites an end that is already recorded."""
    found = db.execute('SELECT incognito FROM engine_run WHERE run_id=? AND ended_at IS NULL',
                       (run_id,)).fetchone()
    if not found:
        return
    cols = [c for c in _END_COLUMNS if fields.get(c) is not None
            and not (found[0] and c in _PRIVATE_COLUMNS)]
    if cols:
        db.execute(f"UPDATE engine_run SET {', '.join(c + '=?' for c in cols)} WHERE run_id=?",
                   [fields[c] for c in cols] + [run_id])


def reveal_run(db: sqlite3.Connection, run_id: str, fields: dict) -> None:
    """A chat row is written private; once its session is known NOT to be
    incognito, its identity is filled in."""
    cols = [c for c in ('project_id', 'session_id', 'cause', 'model', 'feature', 'housekeeping')
            if fields.get(c) is not None]
    db.execute(f"UPDATE engine_run SET incognito=0{''.join(f', {c}=?' for c in cols)} "
               'WHERE run_id=?', [fields[c] for c in cols] + [run_id])


def count_check(db: sqlite3.Connection, row: dict) -> None:
    """A version or login check that uses no model: one row per hour, feature
    and vendor, with a count. Health pages run these all day."""
    row = clean(row)
    hour = row['started_at'][:13]
    found = db.execute(
        "SELECT run_id FROM engine_run WHERE kind='check' AND uses_model=0 AND feature=? "
        "AND provider=? AND incognito=? AND substr(started_at,1,13)=? AND started_at>=? "
        "ORDER BY started_at DESC LIMIT 1",
        (row['feature'], row['provider'], row['incognito'], hour, hour)).fetchone()
    if found:
        db.execute('UPDATE engine_run SET calls=calls+1, ended_at=?, status=? WHERE run_id=?',
                   (row['ended_at'] or row['started_at'], row['status'], found[0]))
    else:
        insert_run(db, row)


def note_meter(db: sqlite3.Connection, *, provider: str, window_kind: str, utilization: float,
               resets_at: Optional[str], seen_at: str) -> None:
    last = db.execute(
        'SELECT id, utilization, resets_at FROM meter_reading WHERE provider=? AND window_kind=? '
        'ORDER BY last_seen_at DESC, id DESC LIMIT 1', (provider, window_kind)).fetchone()
    if last and last[1] == utilization and last[2] == resets_at:
        db.execute('UPDATE meter_reading SET last_seen_at=MAX(last_seen_at, ?) WHERE id=?',
                   (seen_at, last[0]))
        return
    db.execute('INSERT INTO meter_reading (provider, window_kind, utilization, resets_at, '
               'first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?)',
               (provider, window_kind, utilization, resets_at, seen_at, seen_at))


def list_runs(db: sqlite3.Connection, *, since: Optional[str] = None) -> list[dict]:
    q, params = 'SELECT * FROM engine_run', []  # type: ignore[var-annotated]
    if since:
        # Only a run still going reaches in from before `since`: 'seen' and
        # 'end_unknown' rows never get an end, and would count in every range.
        q += " WHERE started_at>=? OR status='running' OR ended_at>=?"
        params = [since, since]
    return [dict(r) for r in db.execute(q + ' ORDER BY started_at DESC', params)]


def list_meter(db: sqlite3.Connection, *, provider: str, window_kind: str) -> list[dict]:
    return [dict(r) for r in db.execute(
        'SELECT * FROM meter_reading WHERE provider=? AND window_kind=? ORDER BY first_seen_at',
        (provider, window_kind))]


def close_abandoned(db: sqlite3.Connection, alive: Iterable[int]) -> int:
    """Open rows whose recording process is gone: the end was never seen."""
    living = {int(p) for p in alive}
    gone = [r[0] for r in db.execute(
        "SELECT run_id, owner_pid FROM engine_run WHERE ended_at IS NULL AND status='running'")
        if not r[1] or int(r[1]) not in living]
    db.executemany("UPDATE engine_run SET status='end_unknown' WHERE run_id=?",
                   [(r,) for r in gone])
    return len(gone)


def prune(db: sqlite3.Connection, cutoff: str) -> dict[str, Any]:
    out = {}
    for table, col in (('engine_run', 'started_at'), ('meter_reading', 'last_seen_at')):
        db.execute(f'DELETE FROM {table} WHERE {col} < ?', (cutoff,))
        out[table] = db.execute('SELECT changes()').fetchone()[0]
    return out
