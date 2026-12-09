"""Durable cadence claims and nudge delivery records, outside the project records."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Iterator

from mc.project_ledger import Ledger


class Checkins:
    def __init__(self, project_dir: Path, project_id: str):
        self.path = Ledger(project_dir, project_id).path.with_suffix('.checkins.sqlite3')

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cadence (
                    id INTEGER PRIMARY KEY CHECK(id=1), signature TEXT, slot TEXT);
                CREATE TABLE IF NOT EXISTS preempted_slots (
                    signature TEXT, slot TEXT, PRIMARY KEY (signature, slot));
                CREATE TABLE IF NOT EXISTS views (
                    sid TEXT PRIMARY KEY, seen REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS nudges (
                    loop TEXT PRIMARY KEY, sid TEXT NOT NULL, at REAL NOT NULL,
                    text TEXT NOT NULL, blocking INTEGER NOT NULL, in_chat INTEGER NOT NULL,
                    attempted_day TEXT, mailed INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS closed_loops (loop TEXT PRIMARY KEY);
                CREATE INDEX IF NOT EXISTS nudges_by_session ON nudges(sid, at);
            """)
            yield db

    def claim(self, signature: str, slot: str) -> bool:
        with self._open() as db:
            return bool(db.execute(
                'INSERT INTO cadence SELECT 1, ?, ? WHERE NOT EXISTS '
                '(SELECT 1 FROM preempted_slots WHERE signature=? AND slot=?) '
                'ON CONFLICT(id) DO UPDATE '
                'SET signature=excluded.signature, slot=excluded.slot '
                'WHERE cadence.signature<>excluded.signature OR cadence.slot<excluded.slot',
                (signature, slot, signature, slot)).rowcount)

    def preempt(self, signature: str, slot: str) -> None:
        with self._open() as db:
            db.execute('INSERT OR IGNORE INTO preempted_slots VALUES (?, ?)', (signature, slot))

    def claimed(self, signature: str, slot: str) -> bool:
        with self._open() as db:
            return db.execute(
                'SELECT 1 FROM cadence WHERE id=1 AND signature=? AND slot>=? '
                'UNION ALL SELECT 1 FROM preempted_slots WHERE signature=? AND slot=?',
                (signature, slot, signature, slot)).fetchone() is not None

    def seen(self, sid: str, at: float) -> None:
        with self._open() as db:
            db.execute('INSERT INTO views VALUES (?, ?) ON CONFLICT(sid) DO UPDATE '
                       'SET seen=max(seen, excluded.seen)', (sid, at))

    def record(self, loop: str, sid: str, at: float, text: str, blocking: bool, chat: bool) -> bool:
        with self._open() as db:
            return bool(db.execute('INSERT OR IGNORE INTO nudges '
                                   '(loop,sid,at,text,blocking,in_chat) VALUES (?,?,?,?,?,?)',
                                   (loop, sid, at, text, blocking, chat)).rowcount)

    def history(self, sid: str) -> list[sqlite3.Row]:
        if not self.path.is_file():
            return []
        with self._open() as db:
            return list(db.execute('SELECT at,text FROM nudges WHERE sid=? AND in_chat=1 ORDER BY at', (sid,)))

    def pending(self, sid: str, now: datetime, *, last_send: float,
                channel: str, open_loops: set[str]) -> list[sqlite3.Row]:
        with self._open() as db:
            view = db.execute('SELECT seen FROM views WHERE sid=?', (sid,)).fetchone()
            seen = max(last_send, view['seen'] if view else 0.)
            rows = list(db.execute('SELECT * FROM nudges WHERE sid=? AND attempted_day IS NULL '
                                   'AND loop NOT IN (SELECT loop FROM closed_loops) ORDER BY '
                                   'blocking DESC, at', (sid,)))
            db.executemany('INSERT OR IGNORE INTO closed_loops VALUES (?)',
                           [(row['loop'],) for row in rows if row['loop'] not in open_loops])
            return [row for row in rows if row['loop'] in open_loops
                    and (channel == 'email' or row['blocking']
                         or (seen < row['at'] <= now.timestamp() - 14400))]

    def may_mail(self, sid: str | None, now: datetime, channel: str, limit: int) -> bool:
        day = now.astimezone().date().isoformat()
        with self._open() as db:
            return db.execute('SELECT 1 FROM nudges WHERE (? IS NULL OR sid=?) AND attempted_day IS NULL '
                              'AND loop NOT IN (SELECT loop FROM closed_loops) '
                              'AND (? OR blocking OR (at<=? AND at>coalesce('
                              '(SELECT seen FROM views WHERE views.sid=nudges.sid),0))) AND '
                              '(SELECT COUNT(*) FROM nudges WHERE attempted_day=?) < ? LIMIT 1',
                              (sid, sid, channel == 'email', now.timestamp() - 14400, day, limit)).fetchone() is not None

    def reserve_email(self, loop: str, day: str, limit: int) -> bool:
        with self._open() as db:
            return bool(db.execute(
                'UPDATE nudges SET attempted_day=? WHERE loop=? AND attempted_day IS NULL '
                'AND (SELECT COUNT(*) FROM nudges WHERE attempted_day=?) < ?',
                (day, loop, day, limit)).rowcount)

    def accepted(self, loop: str) -> None:
        with self._open() as db:
            db.execute('UPDATE nudges SET mailed = 1 WHERE loop=?', (loop,))
