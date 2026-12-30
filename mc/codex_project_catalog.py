"""Cached, read-only snapshots of Codex's desktop projects and thread metadata."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock

from mc.codex_app_projects import AppProjects, _DATABASE, _JSON, read_app_projects
from mc.codex_threads import CodexThread, _newest_database, read_thread_database
from mc.core import _log

_lock = Lock()


@dataclass(frozen=True)
class CodexCatalog:
    apps: AppProjects
    threads: dict[str, CodexThread]


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_size, info.st_mtime_ns


def _database_stamp(path: Path) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    return _stamp(path), _stamp(path.with_name(path.name + '-wal'))


@lru_cache(maxsize=64)
def _report_once(directory: Path, message: str) -> None:
    _log(f'[codex catalog] {message}. Using available history instead.', flush=True)


@lru_cache(maxsize=2)
def _threads(database: Path, stamp: tuple) -> dict[str, CodexThread]:
    try:
        return read_thread_database(database, lambda message: _report_once(database.parent, message))
    except (OSError, sqlite3.Error) as exc:
        _report_once(database.parent, f'could not read {database.name}: {exc}')
        return {}


@lru_cache(maxsize=2)
def _apps(directory: Path, stamp: tuple) -> AppProjects:
    if stamp == ((None, None), None):
        _report_once(directory, 'desktop project database is missing')
        return AppProjects()
    return read_app_projects(directory, include_assignments=True,
                             report=lambda message: _report_once(directory, message))


def read_catalog(directory: Path) -> CodexCatalog:
    # Keep the snapshots independent: a sidebar change need not copy the
    # much larger thread DB. Serialize misses so simultaneous requests share it.
    with _lock:
        try:
            database = _newest_database(directory)
            if database is None:
                _report_once(directory, 'thread database is missing')
            threads = _threads(database, _database_stamp(database)) if database is not None else {}
        except OSError as exc:
            _report_once(directory, f'could not inspect the thread database: {exc}')
            threads = {}
        try:
            apps = _apps(directory, (_database_stamp(directory / _DATABASE), _stamp(directory / _JSON)))
        except OSError as exc:
            _report_once(directory, f'could not inspect the desktop project database: {exc}')
            apps = AppProjects()
    return CodexCatalog(apps, threads)
