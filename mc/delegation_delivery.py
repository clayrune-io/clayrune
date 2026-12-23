"""Durable delivery for child-agent completion notifications.

The child completion is written to the outbox before any transport is started.
The receiver writes the immutable event to its inbox before acknowledging it.
Neither side launches an agent: delivery and parent processing are separate.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from mc import delegation_receipt_header as receipt_header
from mc import empty_turn
from mc import review_hint
from mc import watchdog_end
from mc.callback_shape import task_line
from mc.core import _log
from mc.delegation_settlement import (REFUSED_BEFORE_HANDOFF, REVIEW_NEEDED, UNCERTAIN_CHECK_SECONDS,
                                      SettlementStore, authorize_absence)


RESTART_UNCERTAIN_ERROR = 'provider submission status unknown after restart'

# Set on an agent-log row whose turn finished with the spawner latch already
# spent and no event committed for it: the live path decided that turn owed its
# spawner no wake (a human or an agent follow-up that did not name
# notify_session, a self-started wake). `recover_outbox` must never rebuild it.
WAKE_NOT_OWED_KEY = 'delegation_wake_not_owed'

# What `last_error` of an 'uncertain' inbox row means, as a closed set so the
# status list can say why without echoing free text. Prefix match, first hit
# wins; the second field says whether the parent was provably never handed the
# completion (safe to retry) or may have been (a retry can duplicate it).
_UNCERTAIN_CAUSES = (
    (RESTART_UNCERTAIN_ERROR, 'restart_during_handoff', False),
    ('inbox claim expired', 'claim_expired_before_handoff', True),
    ('parent stdin write acknowledgment is unknown', 'parent_stdin_ack_unknown', False),
    # Raised by _revive_parent_for_delegation before anything is written, as
    # DeliveryNotHandedOff since MC-1216; rows filed uncertain before that carry
    # the same text and are the same case.
    ('parent durable outcome is ambiguous', 'parent_state_ambiguous', True),
    ('parent revival outcome unknown', 'parent_revival_unknown', False),
    ('guarded parent submission outcome unknown', 'parent_submission_unknown', False),
    ('guarded parent submission returned HTTP', 'parent_submission_http_error', False),
    ('parent submission switched session identity', 'parent_session_switched', False),
    ('parent submission entered an in-memory queue', 'parent_queued_in_memory', False),
)


def uncertain_cause(last_error: str) -> tuple[str, bool]:
    """(cause_code, never_handed_off) for an uncertain row's `last_error`."""
    for prefix, code, never_handed in _UNCERTAIN_CAUSES:
        if (last_error or '').startswith(prefix):
            return code, never_handed
    return 'unrecorded', False


def retry_version(row: dict) -> str:
    """Version of a reviewed attempt without exposing the claim's fence token."""
    version = (row['event_id'], row['state'], row['attempts'], row['fence_token'],
               row.get('check_status', ''), row.get('check_requested', 0))
    encoded = json.dumps(version).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


MAX_ATTEMPTS = 8
WAIT_PARENT_BUSY = 'parent_busy'  # inbox.wait_reason of a row deferred to the parent's next idle
LEASE_SECONDS = 30.0
BASE_BACKOFF_SECONDS = 1.0


class DeliveryDeferred(RuntimeError):
    """Parent is busy; safe to retry the same intent later."""


class DeliveryBlocked(RuntimeError):
    """Human/provider intervention is required; never fresh-dispatch."""


class DeliveryUncertain(RuntimeError):
    """A provider submission may have happened; never replay automatically."""


class ConflictingEventIdentity(ValueError):
    """An event id already stored under a different project, parent or payload.

    Still a ValueError: every caller that caught the old bare ValueError keeps
    working. Recovery catches this one alone, to skip the row and go on."""


class DeliveryNotHandedOff(DeliveryUncertain):
    """Failed before the parent could have been handed the message.

    Still an ``uncertain`` subclass so any caller that only knows
    DeliveryUncertain keeps failing closed; `mc.delegation_retry` is what
    tells the two apart and retries this one.
    """


class DeliveryStore(SettlementStore):
    """SQLite-backed child outbox and parent inbox.

    A connection is opened per operation, making close/reopen and process
    restart ordinary cases. ``BEGIN IMMEDIATE`` makes claim/ack idempotent.
    """

    def __init__(self, path: Path, *, max_attempts: int = MAX_ATTEMPTS,
                 clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_attempts = max(1, int(max_attempts))
        self.clock = clock
        self._lock = threading.Lock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
        finally:
            db.close()

    def _init(self) -> None:
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS outbox (
              event_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
              parent_session_id TEXT NOT NULL, payload TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
              next_attempt REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0,
              fence_token TEXT NOT NULL DEFAULT '', recovery_required INTEGER NOT NULL DEFAULT 0,
              last_error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS outbox_ready ON outbox(state, next_attempt, lease_until);
            CREATE TABLE IF NOT EXISTS inbox (
              event_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
              parent_session_id TEXT NOT NULL, payload TEXT NOT NULL,
              state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
              next_attempt REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0,
              fence_token TEXT NOT NULL DEFAULT '', recovery_required INTEGER NOT NULL DEFAULT 0,
              submit_evidence TEXT NOT NULL DEFAULT '',
              last_error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
              accepted_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS inbox_ready ON inbox(state, next_attempt, lease_until);
            CREATE TABLE IF NOT EXISTS completion_sources (
              event_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
              parent_session_id TEXT NOT NULL, payload TEXT NOT NULL,
              created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turn_allocations (
              child_session_id TEXT PRIMARY KEY, next_turn INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS revocations (
              identity TEXT PRIMARY KEY, project_id TEXT NOT NULL,
              session_id TEXT NOT NULL DEFAULT '', event_id TEXT NOT NULL DEFAULT '',
              scope TEXT NOT NULL, created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS revocations_project ON revocations(project_id);
            CREATE INDEX IF NOT EXISTS revocations_session ON revocations(project_id,session_id);
            CREATE TABLE IF NOT EXISTS project_generations (
              project_id TEXT PRIMARY KEY, generation INTEGER NOT NULL
            );
            """)
            # Upgrade databases created by the first draft without destructive
            # rewrites. SQLite has no ADD COLUMN IF NOT EXISTS.
            for table, column, definition in (
                ('outbox', 'fence_token', "TEXT NOT NULL DEFAULT ''"),
                ('outbox', 'recovery_required', "INTEGER NOT NULL DEFAULT 0"),
                ('inbox', 'fence_token', "TEXT NOT NULL DEFAULT ''"),
                ('inbox', 'recovery_required', "INTEGER NOT NULL DEFAULT 0"),
                ('inbox', 'submit_evidence', "TEXT NOT NULL DEFAULT ''"),
                ('inbox', 'handoff_boundary', "TEXT NOT NULL DEFAULT ''"),
                ('inbox', 'turn_completion', "TEXT NOT NULL DEFAULT ''"),
                ('inbox', 'auto_resends', "INTEGER NOT NULL DEFAULT 0"),
                ('inbox', 'check_status', "TEXT NOT NULL DEFAULT ''"),
                ('inbox', 'check_requested', "INTEGER NOT NULL DEFAULT 0"),
                ('inbox', 'live_parent_only', "INTEGER NOT NULL DEFAULT 0"),
                ('inbox', 'wait_reason', "TEXT NOT NULL DEFAULT ''"),
            ):
                columns = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
                if column not in columns:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')

    @staticmethod
    def _payload(project_id: str, parent_session_id: str,
                 payload: dict[str, Any]) -> str:
        # Canonical JSON is immutable and makes duplicate delivery byte-stable.
        envelope = {'project_id': project_id,
                    'parent_session_id': parent_session_id,
                    'payload': payload}
        if 'delivery_generation' in payload:
            envelope['delivery_generation'] = payload['delivery_generation']
        return json.dumps(envelope, ensure_ascii=False,
                           sort_keys=True, separators=(',', ':'))

    @staticmethod
    def _child_from_payload(encoded: str) -> str:
        try:
            value = json.loads(encoded).get('payload', {})
            return str(value.get('child_session_id') or '') if isinstance(value, dict) else ''
        except (TypeError, ValueError, AttributeError):
            return ''

    @staticmethod
    def _revoked(db: sqlite3.Connection, project_id: str, parent_session_id: str,
                 event_id: str = '', encoded: str = '') -> bool:
        generation = db.execute('SELECT generation FROM project_generations WHERE project_id=?',
                                (project_id,)).fetchone()
        current_generation = int(generation['generation']) if generation else 1
        try:
            requested_generation = json.loads(encoded).get('delivery_generation')
        except (TypeError, ValueError, AttributeError):
            requested_generation = None
        if current_generation > 1 and requested_generation != current_generation:
            return True
        if requested_generation is not None and requested_generation != current_generation:
            return True
        if db.execute('SELECT 1 FROM revocations WHERE identity=?',
                      (f'project:{project_id}',)).fetchone():
            return True
        child = DeliveryStore._child_from_payload(encoded)
        for sid in (parent_session_id, child):
            if sid and db.execute('SELECT 1 FROM revocations WHERE identity=?',
                                  (f'session:{project_id}:{sid}',)).fetchone():
                return True
        return bool(event_id and db.execute('SELECT 1 FROM revocations WHERE identity=?',
                                            (f'event:{project_id}:{event_id}',)).fetchone())

    def _revoke(self, project_id: str, *, session_id: str = '', event_id: str = '') -> None:
        """Purge delivery payloads and retain only a minimal replay tombstone."""
        if not project_id:
            raise ValueError('project identity required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            if not session_id and not event_id:
                current = db.execute('SELECT generation FROM project_generations WHERE project_id=?',
                                     (project_id,)).fetchone()
                next_generation = (int(current['generation']) + 1) if current else 2
                db.execute('INSERT INTO project_generations(project_id,generation) VALUES(?,?) '
                           'ON CONFLICT(project_id) DO UPDATE SET generation=excluded.generation',
                           (project_id, next_generation))
            if session_id:
                identity, scope = f'session:{project_id}:{session_id}', 'session'
            elif event_id:
                identity, scope = f'event:{project_id}:{event_id}', 'event'
            else:
                identity, scope = f'project:{project_id}', 'project'
            db.execute('INSERT OR IGNORE INTO revocations(identity,project_id,session_id,event_id,scope,created_at) VALUES(?,?,?,?,?,?)',
                       (identity, project_id, session_id, event_id, scope, now))
            for table in ('outbox', 'inbox', 'completion_sources'):
                rows = db.execute(f'SELECT event_id,parent_session_id,payload FROM {table} WHERE project_id=?',
                                  (project_id,)).fetchall()
                for row in rows:
                    if event_id:
                        matches = row['event_id'] == event_id
                    elif session_id:
                        matches = (row['parent_session_id'] == session_id or
                                   self._child_from_payload(row['payload']) == session_id)
                    else:
                        matches = True
                    if matches:
                        db.execute(f'DELETE FROM {table} WHERE event_id=? AND project_id=?',
                                   (row['event_id'], project_id))
                        db.execute('INSERT OR IGNORE INTO revocations(identity,project_id,session_id,event_id,scope,created_at) VALUES(?,?,?,?,?,?)',
                                   (f'event:{project_id}:{row["event_id"]}', project_id, session_id, row['event_id'], 'event', now))
            if not session_id and not event_id:
                for table in ('outbox', 'inbox', 'completion_sources'):
                    db.execute(f'DELETE FROM {table} WHERE project_id=?', (project_id,))
            db.execute('COMMIT')

    def revoke_session(self, project_id: str, session_id: str) -> None:
        if not session_id:
            raise ValueError('session identity required')
        self._revoke(project_id, session_id=session_id)

    def revoke_event(self, project_id: str, event_id: str) -> None:
        if not event_id:
            raise ValueError('event identity required')
        self._revoke(project_id, event_id=event_id)

    def revoke_project(self, project_id: str) -> None:
        self._revoke(project_id)

    def project_is_revoked(self, project_id: str) -> bool:
        if not project_id:
            raise ValueError('project identity required')
        with self._db() as db:
            return db.execute('SELECT 1 FROM revocations WHERE identity=?',
                              (f'project:{project_id}',)).fetchone() is not None

    def recreate_project(self, project_id: str) -> None:
        """Explicitly open a deleted id; historical event tombstones survive."""
        if not project_id:
            raise ValueError('project identity required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT generation FROM project_generations WHERE project_id=?',
                                 (project_id,)).fetchone()
            next_generation = (int(current['generation']) + 1) if current else 1
            db.execute('INSERT INTO project_generations(project_id,generation) VALUES(?,?) '
                       'ON CONFLICT(project_id) DO UPDATE SET generation=excluded.generation',
                       (project_id, next_generation))
            db.execute("DELETE FROM revocations WHERE identity=? AND scope='project'",
                       (f'project:{project_id}',))
            db.execute('COMMIT')

    def project_generation(self, project_id: str) -> int:
        if not project_id:
            raise ValueError('project identity required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT generation FROM project_generations WHERE project_id=?',
                             (project_id,)).fetchone()
            generation = int(row['generation']) if row else 1
            if row is None:
                db.execute('INSERT INTO project_generations(project_id,generation) VALUES(?,?)',
                           (project_id, generation))
            db.execute('COMMIT')
            return generation

    def enqueue(self, event_id: str, project_id: str, parent_session_id: str,
                payload: dict[str, Any]) -> bool:
        """True only for a NEWLY committed event; False for everything else,
        including an identical event that is already there. A caller that needs
        to tell "already committed" from "refused" uses `enqueue_outcome`."""
        return self.enqueue_outcome(event_id, project_id, parent_session_id, payload) == 'committed'

    def enqueue_outcome(self, event_id: str, project_id: str, parent_session_id: str,
                        payload: dict[str, Any]) -> str:
        """'committed' (new row), 'duplicate' (the identical event is already in
        the outbox -- the wake exists, whatever became of it since) or 'refused'
        (missing identity, revoked, or the insert did not land). A conflicting
        identity still raises ValueError, as `enqueue` always did."""
        if not event_id or not project_id or not parent_session_id:
            return 'refused'
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            encoded = self._payload(project_id, parent_session_id, payload)
            if self._revoked(db, project_id, parent_session_id, event_id, encoded):
                db.execute('ROLLBACK')
                return 'refused'
            old = db.execute("SELECT project_id,parent_session_id,payload FROM outbox WHERE event_id=?",
                             (event_id,)).fetchone()
            if old is not None:
                if (old['project_id'], old['parent_session_id'], old['payload']) != (project_id, parent_session_id, encoded):
                    db.execute('ROLLBACK')
                    raise ConflictingEventIdentity('conflicting completion event identity')
                db.execute('COMMIT')
                return 'duplicate'
            cur = db.execute(
                "INSERT OR IGNORE INTO outbox(event_id,project_id,parent_session_id,payload,created_at)"
                " VALUES(?,?,?,?,?)",
                (event_id, project_id, parent_session_id, encoded, now))
            db.execute('COMMIT')
            return 'committed' if cur.rowcount == 1 else 'refused'

    def accept(self, event_id: str, project_id: str, parent_session_id: str,
               payload: dict[str, Any]) -> bool:
        """Persist receipt atomically; True only for a newly accepted event."""
        if not event_id or not project_id or not parent_session_id:
            raise ValueError('event identity and routing are required')
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            encoded = self._payload(project_id, parent_session_id, payload)
            if self._revoked(db, project_id, parent_session_id, event_id, encoded):
                db.execute('ROLLBACK')
                raise DeliveryBlocked('delivery identity has been revoked')
            trusted = db.execute("SELECT project_id,parent_session_id,payload FROM outbox WHERE event_id=?",
                                (event_id,)).fetchone()
            if trusted is None or (trusted['project_id'], trusted['parent_session_id'], trusted['payload']) != (project_id, parent_session_id, encoded):
                db.execute('ROLLBACK')
                raise ValueError('completion event is not a trusted dispatched child')
            old = db.execute("SELECT project_id,parent_session_id,payload FROM inbox WHERE event_id=?",
                             (event_id,)).fetchone()
            if old is not None:
                if (old['project_id'], old['parent_session_id'], old['payload']) != (project_id, parent_session_id, encoded):
                    db.execute('ROLLBACK')
                    raise ConflictingEventIdentity('conflicting completion event identity')
                db.execute('COMMIT')
                return False
            cur = db.execute(
                "INSERT OR IGNORE INTO inbox(event_id,project_id,parent_session_id,payload,created_at,accepted_at)"
                " VALUES(?,?,?,?,?,?)",
                (event_id, project_id, parent_session_id, encoded, now, now))
            db.execute('COMMIT')
            return cur.rowcount == 1

    def _claim(self, table: str, *, select_for_live_parent=None, select=None) -> Optional[dict[str, Any]]:
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            choose = select_for_live_parent or select
            row = (choose(db, now) if choose is not None
                   else db.execute(
                       f"SELECT * FROM {table} WHERE state='pending' AND next_attempt<=? "
                       "AND lease_until<=? ORDER BY created_at LIMIT 1", (now, now)).fetchone())
            if row is None:
                db.execute('COMMIT')
                return None
            lease = now + LEASE_SECONDS
            token = uuid.uuid4().hex
            new_state = 'dispatch_intent' if table == 'inbox' else 'pending'
            live_parent = ',live_parent_only=1' if select_for_live_parent is not None else ''
            changed = db.execute(
                f"UPDATE {table} SET lease_until=?,fence_token=?,state=?{live_parent} "
                "WHERE event_id=? AND state=? AND lease_until<=?",
                (lease, token, new_state, row['event_id'], row['state'], now)).rowcount
            if changed != 1:
                db.execute('ROLLBACK')
                return None
            db.execute('COMMIT')
            out = dict(row)
            out['fence_token'] = token
            out['state'] = new_state
            if select_for_live_parent is not None:
                out['live_parent_only'] = 1
            return out

    def claim_outbox(self) -> Optional[dict[str, Any]]:
        return self._claim('outbox')

    def claim_inbox(self, *, select_for_live_parent=None, select=None) -> Optional[dict[str, Any]]:
        """`select_for_live_parent` also ties the row to a parent that is in
        memory; `select` only picks which row to claim."""
        return self._claim('inbox', select_for_live_parent=select_for_live_parent, select=select)

    def revalidate_claim(self, table: str, event_id: str, token: str) -> bool:
        """Fence an attempt immediately before action, extending its lease."""
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute(
                f"UPDATE {table} SET lease_until=? WHERE event_id=? AND fence_token=? "
                "AND state=? AND lease_until>?",
                (now + LEASE_SECONDS, event_id, token,
                 'dispatch_intent' if table == 'inbox' else 'pending', now)).rowcount
            db.execute('COMMIT')
            return changed == 1

    def _finish(self, table: str, event_id: str, token: str, ok: bool,
                error: str = '', forced_state: str = '', wait_reason: str = '') -> None:
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(f"SELECT attempts FROM {table} WHERE event_id=?",
                             (event_id,)).fetchone()
            if row is None:
                db.execute('COMMIT')
                return
            attempts = int(row['attempts']) + 1
            # Deferred deliveries can wait indefinitely. The exponent is
            # already above the five-minute cap at 9.
            retry_delay = min(300.0, BASE_BACKOFF_SECONDS * 2 ** min(attempts - 1, 9))
            if ok:
                state, next_at, detail = 'delivered' if table == 'outbox' else 'processed', now, ''
            elif forced_state == 'uncertain':
                state, next_at, detail = forced_state, now + UNCERTAIN_CHECK_SECONDS, error[:1000]
            elif forced_state:
                state = forced_state
                next_at = now + retry_delay if state == 'pending' else now
                detail = error[:1000]
            elif attempts >= self.max_attempts:
                state, next_at, detail = 'recovery_required', now, error[:1000]
            else:
                state, next_at, detail = 'pending', now + retry_delay, error[:1000]
            check = (f",check_status=CASE WHEN handoff_boundary='' THEN '{REFUSED_BEFORE_HANDOFF}' "
                     "ELSE check_status END" if table == 'inbox' and state == 'blocked' else '')
            # Why a row is waiting, written by the attempt that left it pending;
            # any other outcome clears it. Inbox only.
            wait = wait_reason if state == 'pending' and not ok else ''
            wait_set = ',wait_reason=?' if table == 'inbox' else ''
            db.execute(f"UPDATE {table} SET state=?,attempts=?,next_attempt=?,lease_until=0,last_error=?,recovery_required=?{check}{wait_set} "
                       "WHERE event_id=? AND fence_token=? AND state=?",
                       (state, attempts, next_at, detail,
                        1 if state in ('uncertain', 'recovery_required') else 0,
                        *((wait,) if table == 'inbox' else ()),
                        event_id, token, 'dispatch_intent' if table == 'inbox' else 'pending'))
            db.execute('COMMIT')

    def ack_outbox(self, event_id: str, token: str) -> None:
        self._finish('outbox', event_id, token, True)

    def finish_outbox(self, event_id: str, token: str, error: str) -> None:
        self._finish('outbox', event_id, token, False, error)

    def ack_inbox(self, event_id: str, token: str) -> None:
        self._finish('inbox', event_id, token, True)

    def submit_inbox(self, event_id: str, token: str, evidence: dict[str, Any]) -> None:
        """Record that parent submission was accepted; not task success."""
        # A durable Mode-B handoff must carry proof that the real stdin write
        # completed.  The legacy marker remains valid for Mode-A parents.
        write_ack = evidence.get('stdin_write_ack')
        if write_ack is not None and write_ack not in ('written', 'legacy'):
            raise ValueError('parent submission lacks a successful stdin write acknowledgment')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE inbox SET state='submitted',lease_until=0,last_error=?,submit_evidence=? "
                       "WHERE event_id=? AND fence_token=? AND state='dispatch_intent'",
                       ('parent submission accepted; task result not verified',
                        json.dumps(evidence, sort_keys=True), event_id, token))
            db.execute('COMMIT')

    def finish_inbox(self, event_id: str, token: str, error: str,
                     *, state: str = '', wait_reason: str = '') -> None:
        self._finish('inbox', event_id, token, False, error, state, wait_reason)

    def retry(self, table: str, event_id: str, project_id: str, *, reviewed: bool = False,
              expected_version: Optional[str] = None, absence_proof: Optional[dict] = None) -> bool:
        """Explicit operator recovery for blocked/uncertain/recovery rows."""
        if table not in ('outbox', 'inbox'):
            raise ValueError('invalid delivery table')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(f"SELECT * FROM {table} WHERE event_id=? AND project_id=?",
                             (event_id, project_id)).fetchone()
            if row is None:
                db.execute('COMMIT')
                return False
            if absence_proof is not None:
                if (table != 'inbox' or self._revoked(db, project_id, row['parent_session_id'], event_id, row['payload'])
                        or not authorize_absence(db, dict(row), absence_proof)):
                    db.execute('ROLLBACK')
                    return False
                db.execute("UPDATE inbox SET state='pending',recovery_required=0,next_attempt=?,lease_until=0,"
                           "last_error='',handoff_boundary='',turn_completion='',check_status='confirming',live_parent_only=1 "
                           "WHERE event_id=? AND project_id=?", (self.clock(), event_id, project_id))
                db.execute('COMMIT')
                return True
            if row['state'] in ('uncertain', 'recovery_required') and not reviewed:
                db.execute('ROLLBACK')
                raise ValueError('reviewed resolution required before retrying uncertain delivery')
            if reviewed and (row['state'] not in ('blocked', 'uncertain', 'recovery_required')
                             or expected_version != retry_version(dict(row))):
                db.execute('ROLLBACK')
                raise ValueError('Report changed since it was reviewed. Review the latest report before retrying.')
            clear_check = (",handoff_boundary='',turn_completion='',check_status='confirming',live_parent_only=0"
                           if table == 'inbox' else '')
            changed = db.execute(f"UPDATE {table} SET state='pending',recovery_required=0,next_attempt=?,lease_until=0,last_error=''{clear_check} WHERE event_id=? AND project_id=? AND state IN ('blocked','uncertain','recovery_required')",
                       (self.clock(), event_id, project_id))
            db.execute('COMMIT')
            return changed.rowcount == 1

    def record_completion_source(self, event_id: str, project_id: str,
                                 parent_session_id: str, payload: dict[str, Any], *,
                                 revoke_event_id: str = '') -> None:
        """Persist the source and, if provided, fence a superseded event atomically."""
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            encoded = self._payload(project_id, parent_session_id, payload)
            if self._revoked(db, project_id, parent_session_id, event_id, encoded):
                db.execute('ROLLBACK')
                return
            old = db.execute('SELECT project_id,parent_session_id,payload FROM completion_sources WHERE event_id=?', (event_id,)).fetchone()
            if old is not None and (old['project_id'], old['parent_session_id'], old['payload']) != (project_id, parent_session_id, encoded):
                db.execute('ROLLBACK')
                raise ValueError('conflicting completion source')
            db.execute('INSERT OR IGNORE INTO completion_sources(event_id,project_id,parent_session_id,payload,created_at) VALUES(?,?,?,?,?)',
                       (event_id, project_id, parent_session_id, encoded, self.clock()))
            if revoke_event_id:
                db.execute('INSERT OR IGNORE INTO revocations(identity,project_id,event_id,scope,created_at) '
                           "VALUES(?,?,?,'event',?)",
                           (f'event:{project_id}:{revoke_event_id}', project_id, revoke_event_id, self.clock()))
            db.execute('COMMIT')

    def resolve_report(self, event_id: str, project_id: str, *,
                       confirmed: bool = False) -> bool:
        """End a parked report without replay; preserve payload and audit reason.

        Both transport copies must stop: a pending outbox copy must not make a
        resolved inbox report reappear. Active claims cannot be handled here.
        """
        terminal = 'confirmed_in_transcript' if confirmed else 'handled'
        parked = ('blocked', 'uncertain', 'recovery_required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = [(table, db.execute(
                f'SELECT * FROM {table} WHERE event_id=? AND project_id=?',
                (event_id, project_id)).fetchone()) for table in ('inbox', 'outbox')]
            existing = [(table, row) for table, row in rows if row is not None]
            if not existing:
                db.execute('COMMIT')
                return False
            primary = existing[0][1]
            if primary['state'] == terminal:
                db.execute('COMMIT')
                return True
            submitted = (existing[0][0] == 'inbox' and
                         primary['state'] == 'submitted' and primary['handoff_boundary'])
            if (primary['state'] not in parked and not submitted) or (confirmed and existing[0][0] != 'inbox'):
                db.execute('ROLLBACK')
                raise ValueError('report is no longer parked')
            if any(row['state'] == 'dispatch_intent' or
                   (row['state'] == 'pending' and row['lease_until'] > self.clock())
                   for _, row in existing):
                db.execute('ROLLBACK')
                raise ValueError('report handoff is in flight')
            for table, _ in existing:
                db.execute(f"UPDATE {table} SET state=?,lease_until=0,fence_token='',"
                           "recovery_required=0,last_error=? WHERE event_id=? AND project_id=?",
                           (terminal, 'report found in parent transcript' if confirmed else
                            'marked handled without re-delivery', event_id, project_id))
            db.execute('COMMIT')
            return True

    def mark_handled(self, event_id: str, project_id: str) -> bool:
        return self.resolve_report(event_id, project_id)

    def recover_sources(self) -> int:
        recovered = 0
        # Only a source with NO outbox row can need rebuilding (R51). The old
        # SELECT * walked every completion ever recorded, two connections and a
        # write lock each, every drain.
        with self._db() as db:
            rows = db.execute(
                'SELECT s.* FROM completion_sources s '
                'LEFT JOIN outbox o ON o.event_id = s.event_id '
                'WHERE o.event_id IS NULL ORDER BY s.created_at').fetchall()
        for row in rows:
            with self._db() as db:
                if self._revoked(db, row['project_id'], row['parent_session_id'],
                                 row['event_id'], row['payload']):
                    continue
            raw = json.loads(row['payload'])
            if self.enqueue(row['event_id'], row['project_id'], row['parent_session_id'], raw['payload']):
                recovered += 1
        return recovered

    def allocate_turn(self, child_session_id: str) -> int:
        if not child_session_id:
            raise ValueError('child session id required')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT next_turn FROM turn_allocations WHERE child_session_id=?', (child_session_id,)).fetchone()
            turn = int(row['next_turn']) if row else 1
            db.execute('INSERT INTO turn_allocations(child_session_id,next_turn) VALUES(?,?) ON CONFLICT(child_session_id) DO UPDATE SET next_turn=excluded.next_turn', (child_session_id, turn + 1))
            db.execute('COMMIT')
            return turn

    def reconcile(self) -> int:
        """Turn expired inbox dispatch intents into explicit uncertainty."""
        now = self.clock()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            marked = [dict(r) for r in db.execute(
                "SELECT event_id,project_id,parent_session_id,attempts FROM inbox "
                "WHERE state='dispatch_intent' AND lease_until<?", (now,)).fetchall()]
            cur = db.execute("UPDATE inbox SET state='uncertain',recovery_required=1,lease_until=0,last_error=?,next_attempt=? "
                             "WHERE state='dispatch_intent' AND lease_until<?",
                             (RESTART_UNCERTAIN_ERROR, now + UNCERTAIN_CHECK_SECONDS, now))
            db.execute('COMMIT')
        # Nothing re-delivers these on its own, so each one says so, once.
        for r in marked:
            _log(f"[delegation-delivery] inbox {r['event_id']} -> parent "
                 f"{r['parent_session_id']} (project {r['project_id']}): marked uncertain, "
                 f"the handoff was in flight when the server stopped; not retried "
                 f"without review, listed by "
                 f"GET /api/project/{r['project_id']}/agent/delegation/status-list",
                 flush=True)
        return cur.rowcount

    def status(self, table: str, event_id: str, project_id: str) -> Optional[dict[str, Any]]:
        if table not in ('outbox', 'inbox'):
            raise ValueError('invalid delivery table')
        with self._db() as db:
            row = db.execute(f"SELECT * FROM {table} WHERE event_id=? AND project_id=?",
                             (event_id, project_id)).fetchone()
            return dict(row) if row else None

    def payload_usage(self, project_id: str) -> dict[str, Any]:
        """Aggregate logical delivery payload usage for one project.

        ``payload`` is stored as SQLite TEXT.  Casting it to BLOB before
        LENGTH counts the encoded UTF-8 bytes without materialising payload
        rows in Python.  This deliberately excludes agent-log/native
        transcripts and any install-wide SQLite/WAL size.
        """
        if not project_id:
            raise ValueError('project identity required')
        with self._db() as db:
            rows = db.execute(
                """SELECT 'completion_sources' AS table_name, COUNT(*) AS row_count,
                          COALESCE(SUM(LENGTH(CAST(payload AS BLOB))), 0) AS payload_bytes
                     FROM completion_sources WHERE project_id=?
                   UNION ALL
                   SELECT 'outbox' AS table_name, COUNT(*) AS row_count,
                          COALESCE(SUM(LENGTH(CAST(payload AS BLOB))), 0) AS payload_bytes
                     FROM outbox WHERE project_id=?
                   UNION ALL
                   SELECT 'inbox' AS table_name, COUNT(*) AS row_count,
                          COALESCE(SUM(LENGTH(CAST(payload AS BLOB))), 0) AS payload_bytes
                     FROM inbox WHERE project_id=?""",
                (project_id, project_id, project_id),
            ).fetchall()
        tables = {
            row['table_name']: {
                'row_count': int(row['row_count']),
                'payload_bytes': int(row['payload_bytes']),
            }
            for row in rows
        }
        return {
            'tables': tables,
            'row_count': sum(item['row_count'] for item in tables.values()),
            'payload_bytes': sum(item['payload_bytes'] for item in tables.values()),
        }

    def list_recovery_status(self, project_id: str, *, limit: int = 50,
                             offset: int = 0) -> dict[str, Any]:
        """List recoverable delivery state without exposing completion payloads."""
        if not project_id:
            raise ValueError('project identity required')
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        states = ('pending', 'blocked', 'uncertain', 'recovery_required')
        placeholders = ','.join('?' for _ in states)
        with self._db() as db:
            params = [project_id, *states, project_id, *states]
            total = db.execute(
                f"SELECT COUNT(*) FROM (SELECT event_id FROM outbox "
                f"WHERE project_id=? AND state IN ({placeholders}) UNION ALL "
                f"SELECT event_id FROM inbox WHERE project_id=? AND state IN ({placeholders}))",
                params).fetchone()[0]
            rows = db.execute(
                f"SELECT 'outbox' AS table_name,event_id,parent_session_id,state,attempts,"
                f"next_attempt,last_error,recovery_required,created_at,fence_token,'' AS check_status,"
                f"0 AS check_requested,'' AS wait_reason FROM outbox "
                f"WHERE project_id=? AND state IN ({placeholders}) UNION ALL "
                f"SELECT 'inbox' AS table_name,event_id,parent_session_id,state,attempts,"
                f"next_attempt,last_error,recovery_required,created_at,fence_token,check_status,check_requested,wait_reason FROM inbox "
                f"WHERE project_id=? AND state IN ({placeholders}) "
                "ORDER BY created_at DESC, table_name ASC, event_id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset]).fetchall()
        def safe_reason(state: str, raw: str, check_status: str,
                        wait: str) -> tuple[str, str]:
            if check_status == REVIEW_NEEDED:
                return 'submission_outcome_unknown', 'Receipt could not be confirmed; review required.'
            # The stored code wins; the text prefix is only for rows written
            # before the column existed.
            if state == 'pending' and (wait == WAIT_PARENT_BUSY or
                                       (not wait and (raw or '').startswith('parent is busy'))):
                return 'parent_busy', "Waiting for the parent's turn to end; retried automatically."
            if state == 'uncertain':
                return 'submission_outcome_unknown', 'Submission outcome is unknown; review required.'
            if state == 'blocked':
                return 'parent_unavailable', 'Parent is unavailable or busy.'
            if state == 'recovery_required':
                return 'recovery_required', 'Retry limit reached; explicit recovery is required.'
            if raw:
                return 'delivery_failed', 'Delivery attempt failed; explicit recovery may be required.'
            return 'awaiting_delivery', 'Awaiting delivery.'
        def acting_on(row, version: str) -> dict[str, Any]:
            if row['state'] != 'uncertain' and row['check_status'] != REVIEW_NEEDED:
                return {'cause_code': '', 'action': ''}
            code, never_handed = uncertain_cause(row['last_error'])
            check = ('Nothing was handed to the parent, so a retry cannot duplicate it.'
                     if never_handed else
                     'Open the parent session and check whether the completion arrived; '
                     'a retry can duplicate it.')
            policy = ('A proven pre-handoff failure may retry when the parent is available.' if never_handed
                      else 'It is never retried automatically.')
            request_body = json.dumps({'event_id': row['event_id'], 'table': row['table_name'],
                                       'reviewed_resolution': True, 'retry_version': version})
            return {'cause_code': code,
                    'action': f"{check} To retry: POST /api/project/{project_id}/agent/"
                              f"delegation/retry with {request_body}. {policy}"}
        items = []
        for row in rows:
            version = retry_version(dict(row))
            reason_code, reason = safe_reason(row['state'], row['last_error'],
                                              row['check_status'], row['wait_reason'])
            items.append({
                'table': row['table_name'],
                'event_id': row['event_id'],
                'child_session_id': row['event_id'].rsplit(':turn:', 1)[0]
                                    if ':turn:' in row['event_id'] else '',
                'parent_session_id': row['parent_session_id'],
                'state': row['state'],
                'attempts': int(row['attempts']),
                'next_attempt': row['next_attempt'],
                'reason_code': reason_code,
                'reason': reason,
                'recovery_required': bool(row['recovery_required']),
                'created_at': row['created_at'],
                'retry_version': version,
                **acting_on(row, version),
            })
        return {
            'items': items,
            'total': int(total), 'limit': limit, 'offset': offset,
        }

    def recover_outbox(self, entries: list[dict[str, Any]], project_id: str) -> int:
        """Rebuild missing notifications from the durable agent log source."""
        recovered = 0
        conflicts: list[str] = []
        for entry in entries:
            parent = (entry.get('spawned_by_session_id') or '').strip()
            child = (entry.get('session_id') or '').strip()
            if (not parent or not child or entry.get('incognito') or
                    entry.get('status') not in ('completed', 'error', 'stopped')):
                continue
            if entry.get(WAKE_NOT_OWED_KEY):
                # The turn finished without owing its spawner a wake (MC-1196).
                continue
            exact = entry.get('delegation_completion')
            if not isinstance(exact, dict):
                # Pre-contract rows have only a truncated display summary and
                # are not safe to reinterpret as immutable completion events.
                continue
            event_id = exact.get('event_id') or event_id_for_turn(
                child, int(entry.get('delegation_turn', 1)))
            try:
                if self.enqueue(event_id, project_id, parent, exact):
                    recovered += 1
            except ConflictingEventIdentity:
                # MC-1196: the stored event wins and stays untouched. Skip this
                # row and keep going: one conflict used to abort the whole log,
                # leaving every later row unexamined.
                conflicts.append(event_id)
        if conflicts:
            more = f' (+{len(conflicts) - 3} more)' if len(conflicts) > 3 else ''
            _log(f'[delegation-delivery] log recovery skipped {len(conflicts)} row(s) of '
                 f'project {project_id} with a conflicting completion event identity: '
                 f'{", ".join(conflicts[:3])}{more}')
        return recovered

    def committed_payload(self, event_id: str, project_id: str,
                          parent_session_id: str) -> Optional[dict[str, Any]]:
        """The completion payload already committed to the outbox for this
        event under this project and parent, or None (absent or a different
        project/parent). Read-only."""
        return self._read_payload('outbox', event_id, project_id, parent_session_id)

    def completion_source_payload(self, event_id: str, project_id: str,
                                  parent_session_id: str) -> Optional[dict[str, Any]]:
        """Read the durable source, including before the outbox insert."""
        return self._read_payload('completion_sources', event_id, project_id, parent_session_id)

    def _read_payload(self, table: Literal['outbox', 'completion_sources'], event_id: str,
                      project_id: str, parent_session_id: str) -> Optional[dict[str, Any]]:
        with self._db() as db:
            row = db.execute(f'SELECT project_id,parent_session_id,payload FROM {table} '
                             'WHERE event_id=?', (event_id,)).fetchone()
        if row is None or (row['project_id'], row['parent_session_id']) != (project_id, parent_session_id):
            return None
        try:
            value = json.loads(row['payload']).get('payload')
        except (TypeError, ValueError, AttributeError):
            return None
        return value if isinstance(value, dict) else None


def event_id_for_turn(child_session_id: str, turn_number: int) -> str:
    return f'{child_session_id}:turn:{max(1, int(turn_number))}'


def callback_payload(child: dict[str, Any], summary: str, event_id: str) -> dict[str, Any]:
    character = child.get('character')
    if isinstance(character, dict):
        who = character.get('agent_name') or character.get('display_name') or character.get('name') or 'agent'
    else:
        who = character or child.get('provider') or 'agent'
    # A turn that ended with no reply text and no tool calls (mc/empty_turn.py)
    # reads as a failure to the spawner, with the reason where the reply
    # would have been -- not "status=completed" over an empty message.
    summary, status = empty_turn.callback_view(
        child, summary, child.get('status', 'unknown'))
    # A chat the watchdog ended did not finish: name who ended it, and do not call
    # a line from the middle of the work its final message.
    ended_by = watchdog_end.reason(child)
    last_words = (f"{ended_by}\n\nThe last text it wrote before that, not a final message:\n"
                  if ended_by else "Its final message:\n")
    result = {'event_id': event_id, 'child_session_id': child.get('session_id', ''),
            'who': who, 'status': status,
            'task': child.get('task', ''), 'summary': summary or '',
            'provider': child.get('provider', 'claude'),
            'model': child.get('agent_model') or child.get('model') or '',
            'message': (f"[dispatched agent finished] {who} (session {child.get('session_id', '')[:12]}) "
                        f"ended with status={status}. {receipt_header.tag(event_id)}\n\n{task_line(child)}\n\n"
                        f"{last_words}{summary or ''}\n\nThis is the callback you asked for at dispatch. Continue "
                        "the work it was part of -- do not re-dispatch it."
                        f"{review_hint.line(child)}")}
    if '_delivery_generation' in child:
        result['delivery_generation'] = child['_delivery_generation']
    return result


def drain_once(store: DeliveryStore, *, send_outbox: Callable[[dict[str, Any]], None],
               process_inbox: Callable[[dict[str, Any]], Any],
               claim_inbox: Optional[Callable[[], Optional[dict[str, Any]]]] = None) -> int:
    """Drain at most one item of each kind; safe to call concurrently.

    An inbox item may take the chat's other waiting reports along in
    `row['_companions']` (mc/delegation_batch.py). They went in one message, so
    they share its outcome, each written under the row's own token."""
    # Restart may occur after a fresh claim was persisted but before the next
    # loop tick. Reconcile every drain, not only once at boot.
    store.reconcile()
    store.recover_sources()
    done = 0
    row = store.claim_outbox()
    if row:
        try:
            send_outbox(row)
            store.ack_outbox(row['event_id'], row['fence_token'])
            done += 1
        except Exception as exc:
            store.finish_outbox(row['event_id'], row['fence_token'], str(exc))
    row = (claim_inbox or store.claim_inbox)()
    if row:
        try:
            evidence = process_inbox(row) or {'event_id': row['event_id']}
            store.submit_inbox(row['event_id'], row['fence_token'], evidence)
            done += 1
            for other in row.get('_companions', ()):
                store.submit_inbox(other['event_id'], other['fence_token'],
                                   {**evidence, 'handed_over_with': row['event_id']})
                done += 1
        except Exception as exc:
            from mc.delegation_retry import classify_inbox_failure  # imports this module
            for failed in (row, *row.get('_companions', ())):
                state = classify_inbox_failure(failed, exc)
                store.finish_inbox(failed['event_id'], failed['fence_token'], str(exc), state=state,
                                   wait_reason=(WAIT_PARENT_BUSY if isinstance(exc, DeliveryDeferred) else ''))
    return done
