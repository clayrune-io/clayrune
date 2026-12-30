"""Codex's own record of each chat: the folder it is in now, and its title.

A rollout file keeps the folder a chat STARTED in, forever. The desktop app lets
the user move a chat into a project, and records that only in its thread
database, `~/.codex/state_<n>.sqlite`. Without it a moved chat looks like it still
lives in the throwaway folder the app made for it (`Documents/Codex/<date>/i-x20-2`).

Read-only: the file is opened with `mode=ro`, and as `immutable` when no Codex
process has it open, so SQLite never adds or changes a file in `~/.codex`.
"""
from __future__ import annotations

import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from mc.codex_sqlite_snapshot import open_snapshot
from mc.core import _log
from mc.project_import_about import short_title

_DATABASE_RE = re.compile(r'state_(\d+)\.sqlite')
# The chat list asks on every refresh and the database can be hundreds of MB.
_FOLDERS_TTL = 60.0
_folders: dict[str, tuple[float, dict[str, str]]] = {}


@dataclass(frozen=True)
class CodexThread:
    cwd: str    # '' when Codex has none
    title: str  # '' when the chat has no title and no message


def _newest_database(codex_dir: Path) -> Path | None:
    """The number is Codex's schema version. An update can leave the older file behind."""
    try:
        found = [(int(m.group(1)), p) for p in codex_dir.iterdir() if (m := _DATABASE_RE.fullmatch(p.name))]
    except OSError:
        return None
    return max(found)[1] if found else None


def _plain(path: object) -> str:
    """Drop the `\\\\?\\` prefix the app puts on Windows folders."""
    text = path if isinstance(path, str) else ''
    if text.startswith('\\\\?\\UNC\\'):
        return '\\\\' + text[8:]
    return text.removeprefix('\\\\?\\')


def _read(codex_dir: Path, optional: tuple[str, ...], *, snapshot: bool = False) -> list[tuple]:
    """(id, cwd, *optional) for every thread. [] when there is no readable database."""
    database = _newest_database(codex_dir)
    if database is None:
        return []
    in_use = all(database.with_name(database.name + end).exists() for end in ('-wal', '-shm'))
    uri = f'{database.resolve().as_uri()}?mode=ro' + ('' if in_use else '&immutable=1')
    try:
        reader = open_snapshot(database) if snapshot else closing(sqlite3.connect(uri, uri=True, timeout=1))
        with reader as db:
            columns = {row[1] for row in db.execute('PRAGMA table_info(threads)')}
            if not {'id', 'cwd'} <= columns:
                return []
            wanted = ['id', 'cwd', *(f'substr({c}, 1, 4000)' if c in columns else "''" for c in optional)]
            rows = db.execute(f"SELECT {', '.join(wanted)} FROM threads").fetchall()
    except (OSError, sqlite3.Error) as e:
        _log(f'[project-import] could not read the Codex chat list {database.name}: {e}', flush=True)
        return []
    return [row for row in rows if isinstance(row[0], str)]


def read_threads(codex_dir: Path, *, snapshot: bool = False) -> dict[str, CodexThread]:
    """{thread id: thread}. Empty when there is no readable database."""
    return {row[0]: CodexThread(_plain(row[1]), next(filter(None, map(short_title, row[2:])), ''))
            for row in _read(codex_dir, ('name', 'title', 'first_user_message'), snapshot=snapshot)}


def current_folder(codex_dir: Path, thread_id: str | None) -> str:
    """The folder a chat is in now, up to a minute old. '' when Codex has no record of it."""
    key, now = str(codex_dir), time.monotonic()
    read_at, folders = _folders.get(key, (0.0, {}))
    if key not in _folders or now - read_at > _FOLDERS_TTL:
        folders = {row[0]: _plain(row[1]) for row in _read(codex_dir, ())}
        _folders[key] = (now, folders)
    return folders.get(thread_id or '', '')
