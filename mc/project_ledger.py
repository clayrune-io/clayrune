"""Bounded, server-written project facts. The original records own their state."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Iterator, TypedDict

from mc import off_record
from mc.core import _log

MAX_ENTRIES = 2000
_project_dir: Path | None = None


class Source(TypedDict):
    event_type: str
    id: str
    timestamp: str
    session_id: str | None


class Fact(TypedDict):
    source: Source
    details: dict[str, str | int | bool | None]


def epoch(value: object) -> float:
    if isinstance(value, (float, int)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            stamp = datetime.fromisoformat(value)
            return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
        except (ValueError, OverflowError, OSError):
            return 0
    return 0


def fact(kind: str, event_id: str, at: object, session: str | None = None,
         **details: str | int | bool | None) -> Fact:
    return {'source': {'event_type': kind, 'id': event_id,
                       'timestamp': datetime.fromtimestamp(epoch(at), timezone.utc).isoformat(),
                       'session_id': session or None}, 'details': details}


def _bounded(value: Fact) -> Fact:
    # Only identifiers, enum values and numeric metadata enter this store.
    # Refuse malformed oversized identifiers without copying them into logs.
    if any(isinstance(field, str) and len(field) > 512 for field in
           (*value['source'].values(), *value['details'].values())):
        raise ValueError('oversized ledger metadata')
    return value


class Ledger:
    def __init__(self, project_dir: Path, project_id: str):
        self.project_id = project_id
        key = hashlib.sha256(project_id.encode('utf-8')).hexdigest()
        self.path = project_dir.parent / 'project_ledgers' / f'{key}.sqlite3'

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS facts ('
                       'kind TEXT, id TEXT, at REAL, value TEXT, PRIMARY KEY(kind,id))')
            db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER)')
            yield db

    def snapshot(self) -> tuple[list[Fact], int, bool]:
        with self._open() as db:
            db.execute('BEGIN')
            rows = [json.loads(value) for (value,) in db.execute('SELECT value FROM facts')]
            meta = dict(db.execute('SELECT key,value FROM meta'))
        return rows, meta.get('evicted', 0), bool(meta.get('backfilled'))

    def write(self, values: Iterable[Fact], *, backfill: bool = False,
              continuity: tuple[str, str] | None = None) -> None:
        rows = [(_bounded(v)['source']['event_type'], v['source']['id'],
                 epoch(v['source']['timestamp']), json.dumps(v, ensure_ascii=False)) for v in values]
        with self._open() as db:
            db.execute('BEGIN IMMEDIATE')
            if backfill and db.execute("SELECT 1 FROM meta WHERE key='backfilled'").fetchone():
                return
            if continuity is not None:
                owner, updated = continuity
                cursor, version = f'continuity:{owner}', int(epoch(updated) * 1_000_000)
                saved = db.execute('SELECT value FROM meta WHERE key=?', (cursor,)).fetchone()
                if saved is not None and saved[0] > version:
                    return
                db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (cursor, version))
                db.execute("DELETE FROM meta WHERE rowid IN (SELECT rowid FROM meta WHERE key LIKE 'continuity:%' "
                           'ORDER BY value DESC,rowid DESC LIMIT -1 OFFSET ?)', (MAX_ENTRIES,))
                old = {r[0] for r in db.execute("SELECT id FROM facts WHERE kind IN "
                      "('continuity_promise','continuity_thread') "
                      "AND json_extract(value, '$.details.owner')=?", (owner,))}
                db.executemany("DELETE FROM facts WHERE kind IN ('continuity_promise','continuity_thread') AND id=?",
                               ((key,) for key in old - {row[1] for row in rows}))
            omitted = 0
            if len(rows) > MAX_ENTRIES:
                # Avoid provisioning disk pages for an arbitrarily large
                # historical source only to delete them in the same commit.
                unique = {(kind, key): (kind, key, at, value)
                          for kind, key, at, value in reversed(rows)}
                existing = set(db.execute('SELECT kind,id FROM facts'))
                fresh = sorted((row for key, row in unique.items() if key not in existing),
                               key=lambda row: row[2], reverse=True)
                omitted = max(0, len(fresh) - MAX_ENTRIES)
                rows = fresh[:MAX_ENTRIES]
            db.executemany('INSERT INTO facts VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE '
                           "SET at=excluded.at,value=excluded.value WHERE facts.kind='user_turn' "
                           'AND excluded.at>facts.at', rows)
            if backfill:
                db.execute("INSERT INTO meta VALUES('backfilled',1)")
            evicted = omitted + db.execute(
                "DELETE FROM facts WHERE rowid IN (SELECT rowid FROM facts ORDER BY "
                "CASE WHEN rowid=(SELECT rowid FROM facts WHERE kind='server_restart_observed' "
                "ORDER BY at DESC,rowid DESC LIMIT 1) THEN 0 ELSE 1 END, "
                'at DESC,rowid DESC LIMIT -1 OFFSET ?)', (MAX_ENTRIES,)).rowcount
            if evicted:
                db.execute("INSERT INTO meta VALUES('evicted',?) ON CONFLICT(key) "
                           'DO UPDATE SET value=value+excluded.value', (evicted,))
        if evicted:
            _log(f'[project-ledger] {self.project_id}: cap {MAX_ENTRIES}, evicted {evicted} facts', flush=True)


def configure(project_dir: Path) -> None:
    global _project_dir
    _project_dir = project_dir


def record(project_id: str, *values: Fact, continuity: tuple[str, str] | None = None) -> None:
    if not project_id or _project_dir is None:
        return
    try:
        Ledger(_project_dir, project_id).write(values, continuity=continuity)
    except (OSError, sqlite3.Error, ValueError) as exc:
        _log(f'[project-ledger] {project_id}: write failed ({type(exc).__name__}): {exc}', flush=True)


def dispatch_facts(row: dict[str, Any], *, completed: bool,
                   code: dict[str, Any] | None = None) -> Iterator[Fact]:
    sid = row.get('session_id')
    if not sid or row.get('housekeeping'):
        return
    parent = row.get('spawned_by_session_id') or row.get('dispatched_by_session_id')
    started = row.get('started_at') or row.get('ts')
    trigger = row.get('trigger_type')
    if started and ((parent and parent != sid) or trigger == 'dispatch'):
        yield fact('dispatch_started', sid, started, sid, parent_session_id=parent or None,
                   trigger_type=trigger)
    if completed and row.get('ts'):
        eid = f"{sid}:turn:{row.get('delegation_turn', 1)}"
        # A stopped or failed run can still have a child report. Use only a
        # completed turn as evidence that a session acted after delivery.
        if row.get('status') in ('completed', 'idle'):
            yield fact('turn_ended', f"{eid}:{row['ts']}", row['ts'], sid)
        callback = row.get('spawned_by_session_id', parent)
        if callback and callback != sid and not row.get('delegation_wake_not_owed'):
            # Keep a positive SHA even if automatic merge-back deletes the ref.
            info = code or {}
            commits = str(info.get('head_commits') or '')
            yield fact('child_turn_ended', eid, row['ts'], sid, parent_session_id=callback,
                       report_only=info.get('status') == 'ok' and not commits,
                       tip=info.get('ledger_tip'))


def record_dispatch(project_id: str, row: dict[str, Any], *, completed: bool = False,
                    code: dict[str, Any] | None = None) -> None:
    if _project_dir is not None and not off_record.is_off_record(row):
        values = tuple(dispatch_facts(row, completed=completed, code=code))
        if values:
            record(project_id, *values)


def observe_user_turn(project_id: str, session_id: str, at: float) -> None:
    """Record only a server-acknowledged human send. No message text is stored."""
    try:
        if session_id and not off_record.id_off_record(session_id):
            record(project_id, fact('user_turn', session_id, at, session_id))
    except Exception as exc:
        _log(f'[project-ledger] {project_id}: user turn observation failed: {exc}', flush=True)


def record_job(job: dict[str, Any], *, finished: bool = False) -> None:
    # Called from the job watcher ahead of the finish follow-up: never raise.
    try:
        _record_job(job, finished=finished)
    except Exception as exc:
        _log(f"[project-ledger] job {str(job.get('job_id'))[:8]}: record failed: {exc}", flush=True)


def _record_job(job: dict[str, Any], *, finished: bool = False) -> None:
    sid = job['session_id']
    if _project_dir is None or off_record.is_off_record({'session_id': sid}):
        return
    key = f"job:{job['job_id']}"
    value = (fact('job_exited', key, job['finished_at'], sid, exit_code=job['exit_code'],
                  timed_out=job['timed_out']) if finished else
             fact('job_started', key, job['started_at'], sid))
    record(job['project_id'], value)


def backlog_facts(record: dict[str, Any]) -> Iterator[Fact]:
    for item in record.get('backlog') or []:
        if not isinstance(item, dict) or not item.get('id'):
            continue
        for change in item.get('status_history') or []:
            if isinstance(change, dict) and change.get('ts') and change.get('to'):
                yield fact('backlog_status_changed', f"{item['id']}:{change['ts']}:{change['to']}",
                           change['ts'], backlog_id=item['id'], status=change['to'])


def observe_backlog(project_id: str, project: dict[str, Any],
                    prior: dict[str, str]) -> None:
    # Runs inside save_project after the write lands: never raise.
    try:
        _observe_backlog(project_id, project, prior)
    except Exception as exc:
        _log(f'[project-ledger] {project_id}: backlog observation failed: {exc}', flush=True)


def _observe_backlog(project_id: str, project: dict[str, Any],
                     prior: dict[str, str]) -> None:
    if _project_dir is None:
        return
    latest = backlog_heads(project)
    changed = {item_id for item_id, head in latest.items() if head != prior.get(item_id)}
    values = tuple(v for v in backlog_facts(project)
                   if v['details']['backlog_id'] in changed
                   and epoch(v['source']['timestamp']) > epoch(prior.get(str(v['details']['backlog_id']))))
    if values:
        record(project_id, *values)


def backlog_heads(project: dict[str, Any]) -> dict[str, str]:
    return {str(item['id']): str(history[-1].get('ts') or '')
            for item in project.get('backlog') or [] if isinstance(item, dict) and item.get('id')
            and (history := item.get('status_history')) and isinstance(history, list)
            and isinstance(history[-1], dict)}


def thread_id(kind: str, owner: str, text: str) -> str:
    return hashlib.sha256(f'{kind}\0{owner}\0{text}'.encode('utf-8')).hexdigest()


def continuity_facts(owner: str, current: dict[str, Any], sid: str | None) -> Iterator[tuple[Fact, str]]:
    for kind, slot in (('continuity_promise', 'commitments'), ('continuity_thread', 'threads')):
        for line in current.get(slot) or []:
            at = current.get('updated')
            if kind == 'continuity_thread':
                at = (current.get('thread_confirmed') or {}).get(line) or at
            yield fact(kind, thread_id(kind, owner, line), at, sid, owner=owner), line


def record_continuity(project: dict[str, Any], owner: str, sid: str,
                      current: dict[str, Any]) -> None:
    if _project_dir is None or off_record.is_off_record({'session_id': sid}):
        return
    record(project['id'], *(value for value, _ in continuity_facts(owner, current, sid)),
           continuity=(owner, current['updated']))
