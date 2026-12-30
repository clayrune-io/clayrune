"""Local cache for transcript cards and validated model decisions."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from mc.locations import clayrune_home
from mc.project_compose_cards import ChatCard

_VERSION = 1


class ComposeCache:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute('''CREATE TABLE IF NOT EXISTS compose_cache (
            version INTEGER, kind TEXT, id TEXT, signature TEXT, value TEXT,
            PRIMARY KEY (version, kind, id))''')

    def get(self, kind: str, key: str, signature: str) -> str | None:
        row = self.db.execute('SELECT value FROM compose_cache WHERE version=? AND kind=? AND id=? AND signature=?',
                              (_VERSION, kind, key, signature)).fetchone()
        return row[0] if row else None

    def put(self, kind: str, key: str, signature: str, value: str) -> None:
        self.db.execute('INSERT OR REPLACE INTO compose_cache VALUES (?, ?, ?, ?, ?)',
                        (_VERSION, kind, key, signature, value))

    def card(self, key: str, signature: str) -> ChatCard | None:
        raw = self.get('card', key, signature)
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            for name in ('first', 'last', 'paths'):
                data[name] = tuple(data[name])
            return ChatCard(**data)
        except (TypeError, KeyError, ValueError):
            return None

    def save_card(self, key: str, signature: str, card: ChatCard) -> None:
        self.put('card', key, signature, json.dumps(asdict(card), ensure_ascii=False))

    def checkpoint(self) -> None:
        """Keep completed reads reusable after a cancellation or a crash."""
        self.db.commit()


@contextmanager
def open_cache(path: Path | None = None) -> Iterator[ComposeCache]:
    path = path if path is not None else clayrune_home() / 'cache' / 'project-compose.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        cache = ComposeCache(db)
        yield cache
        db.commit()
    finally:
        db.close()
