"""Saved transcripts for the synthetic voice test chat."""

from contextlib import closing
from pathlib import Path
import sqlite3
import time


class VoiceTranscript:
    def __init__(self, root: Path):
        self.path = root / 'voice-test.sqlite3'

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.execute('''CREATE TABLE IF NOT EXISTS voice_turn (
            session_id TEXT NOT NULL, event_id TEXT NOT NULL, role TEXT NOT NULL,
            text TEXT NOT NULL, timestamp REAL NOT NULL, PRIMARY KEY(session_id, event_id)
        )''')
        return db

    def append(self, sid: str, event_id: str, role: str, text: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO voice_turn VALUES (?, ?, ?, ?, ?)',
                       (sid, event_id, role, text, time.time()))

    def read(self, sid: str) -> list[dict]:
        if not self.path.exists():
            return []
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT role, text, timestamp FROM voice_turn '
                              'WHERE session_id = ? ORDER BY rowid', (sid,))
            return [dict(row) for row in rows]
