"""Decode the Codex thread index from a copied database."""
from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mc.codex_sqlite_snapshot import open_snapshot

_DATABASE_RE = re.compile(r'state_(\d+)\.sqlite')


@dataclass(frozen=True)
class CodexThread:
    cwd: str
    title: str
    opener: str = ''
    recency: float = 0
    source: str = ''
    originator: str = ''
    thread_source: str = ''
    archived: bool = False
    spawned: bool = False


def _newest_database(codex_dir: Path) -> Path | None:
    """An app update can leave an earlier schema version behind."""
    try:
        found = [(int(m.group(1)), p) for p in codex_dir.iterdir() if (m := _DATABASE_RE.fullmatch(p.name))]
    except FileNotFoundError:
        return None
    return max(found)[1] if found else None


def _plain(path: object) -> str:
    """Drop the extended-length prefix used by the app on Windows."""
    text = path if isinstance(path, str) else ''
    if text.startswith('\\\\?\\UNC\\'):
        return '\\\\' + text[8:]
    return text.removeprefix('\\\\?\\')


def _string(value: object) -> str:
    return value if isinstance(value, str) else ''


def _recency(ms: object, seconds: object) -> float:
    for value, scale in ((ms, 1000), (seconds, 1)):
        if isinstance(value, (int, float)) and math.isfinite(value) and 0 < value / scale < 253402300800:
            return value / scale
    return 0


def read_thread_database(database: Path, report: Callable[[str], None]) -> dict[str, CodexThread]:
    with open_snapshot(database) as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(threads)')}
        if not {'id', 'cwd'} <= columns:
            raise sqlite3.DatabaseError('older thread schema without id and cwd')
        if not columns.intersection({'recency_at_ms', 'recency_at'}):
            report(f'{database.name} uses an older thread schema without recency')
        wanted = ('name', 'title', 'first_user_message', 'recency_at_ms', 'recency_at', 'source',
                  'originator', 'thread_source', 'archived', 'attached_thread_parent_id')
        selected = ', '.join(
            (f'substr({column}, 1, 4000)' if column in wanted[:3] else column)
            if column in columns else 'NULL' for column in wanted
        )
        rows = db.execute(f'SELECT id, cwd, {selected} FROM threads').fetchall()
        edge_columns = {row[1] for row in db.execute('PRAGMA table_info(thread_spawn_edges)')}
        children = ({row[0] for row in db.execute('SELECT child_thread_id FROM thread_spawn_edges')}
                    if 'child_thread_id' in edge_columns else set())
    threads = {
        thread_id: CodexThread(
            _plain(cwd), _string(name).strip() or _string(title).strip(),
            _string(opener), _recency(ms, seconds), _string(source), _string(originator),
            _string(thread_source), archived == 1, thread_id in children or bool(parent),
        )
        for (thread_id, cwd, name, title, opener, ms, seconds, source, originator,
             thread_source, archived, parent) in rows if isinstance(thread_id, str)
    }
    for child in children - threads.keys():
        if isinstance(child, str):
            threads[child] = CodexThread('', '', spawned=True)
    return threads
