"""Cached desktop projects and read-only Codex thread metadata."""
from __future__ import annotations

import sqlite3
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic, time

from mc.codex_app_projects import AppProjects, _DATABASE, _JSON, read_app_projects
from mc.codex_threads import CodexThread, _newest_database, read_thread_database
from mc.core import _log

_lock = Lock()
_THREAD_TTL = 60.0
_MISS_RETRY = 2.0


@dataclass
class _ThreadIndex:
    database: Path
    read_at: float
    expires_at: float
    threads: dict[str, CodexThread]
    recent: dict[str, CodexThread] = field(default_factory=dict)
    retry_at: dict[str, float] = field(default_factory=dict)

    def lookup(self, thread_id: str, rollout_mtime: float | None) -> CodexThread | None:
        thread = self.threads.get(thread_id) or self.recent.get(thread_id)
        if thread is not None or (rollout_mtime is not None and rollout_mtime <= self.read_at):
            return thread
        # A new rollout can land after the bulk read. Query only that ID and
        # briefly cache misses in case the CLI hasn't committed the row yet.
        with _lock:
            thread = self.recent.get(thread_id)
            if thread is not None or monotonic() < self.retry_at.get(thread_id, 0):
                return thread
            thread = _read_threads(self.database, thread_id=thread_id).get(thread_id)
            if thread is None:
                self.retry_at[thread_id] = monotonic() + _MISS_RETRY
            else:
                self.recent[thread_id] = thread
                self.retry_at.pop(thread_id, None)
            return thread


_indexes: OrderedDict[Path, _ThreadIndex] = OrderedDict()


@dataclass(frozen=True)
class CodexCatalog:
    apps: AppProjects
    _index: _ThreadIndex | None

    @property
    def threads(self) -> dict[str, CodexThread]:
        return self._index.threads if self._index is not None else {}

    def thread_for(self, thread_id: str, rollout_mtime: float | None = None) -> CodexThread | None:
        return self._index.lookup(thread_id, rollout_mtime) if self._index is not None and thread_id else None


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


def _read_threads(database: Path, *, thread_id: str | None = None) -> dict[str, CodexThread]:
    try:
        return read_thread_database(database, lambda message: _report_once(database.parent, message),
                                    thread_id=thread_id)
    except (OSError, sqlite3.Error) as exc:
        _report_once(database.parent, f'could not read {database.name}: {exc}')
        return {}


def _thread_index(database: Path) -> _ThreadIndex:
    now = monotonic()
    index = _indexes.get(database)
    if index is None or now >= index.expires_at:
        index = _ThreadIndex(database, time(), now + _THREAD_TTL, _read_threads(database))
        _indexes[database] = index
    _indexes.move_to_end(database)
    if len(_indexes) > 4:
        _indexes.popitem(last=False)
    return index


@lru_cache(maxsize=2)
def _apps(directory: Path, stamp: tuple) -> AppProjects:
    if stamp == ((None, None), None):
        _report_once(directory, 'desktop project database is missing')
        return AppProjects()
    return read_app_projects(directory, include_assignments=True,
                             report=lambda message: _report_once(directory, message))


def read_catalog(directory: Path) -> CodexCatalog:
    # A busy WAL does not invalidate the thread index. Sidebar edits still
    # invalidate the independently cached project settings.
    with _lock:
        index = None
        try:
            database = _newest_database(directory)
            if database is None:
                _report_once(directory, 'thread database is missing')
            else:
                index = _thread_index(database)
        except OSError as exc:
            _report_once(directory, f'could not inspect the thread database: {exc}')
        try:
            apps = _apps(directory, (_database_stamp(directory / _DATABASE), _stamp(directory / _JSON)))
        except OSError as exc:
            _report_once(directory, f'could not inspect the desktop project database: {exc}')
            apps = AppProjects()
    return CodexCatalog(apps, index)
