"""Locate Claude transcripts without relisting the projects root on each poll."""

from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from glob import escape
import os
from pathlib import Path
import re
from threading import Condition, Event, Thread
from time import monotonic, time_ns

from mc.core import _log


_WORKTREE_SEPARATOR = '--clayrune-agents-'
_MAX_INDEX_ENTRIES = 32_768
# Backstop for a directory whose timestamp did not reflect a membership change.
_REFRESH_SECONDS = 30
# A folder added within the same file-clock tick as a scan leaves the parent's
# timestamp unchanged (measured on NTFS: up to 10 ms later). A listing taken this
# close to the last change is therefore not reused.
_TICK_NS = 100_000_000
_MISS_SECONDS = 5
_MISS_REFRESH_SECONDS = 4
_MAX_POLL_RESULTS = 4096


@dataclass(frozen=True)
class _WorktreeIndex:
    stamp: tuple[int, int, int, int]
    expires_at: float
    folders: dict[str, list[Path]] | None
    settled: bool


@dataclass(frozen=True)
class _PollResult:
    path: Path | None
    checked_at: float
    encodings: tuple[str, ...]


_PollKey = tuple[Path, str, str]
# Keep only the most recently indexed home.
_index_cache: dict[Path, _WorktreeIndex] = {}
_index_lock = Condition()
_poll_results: OrderedDict[_PollKey, _PollResult] = OrderedDict()
_pending_misses: dict[_PollKey, _PollResult] = {}
_miss_worker_running = Event()


def _scan_worktree_folders(home: Path) -> dict[str, list[Path]] | None:
    folders: dict[str, list[Path]] = {}
    count = 0
    with os.scandir(home) as entries:
        for entry in entries:
            name = os.path.normcase(entry.name)
            # A project can itself be inside a worktree. Index every literal
            # prefix that the old suffix glob would have matched.
            offset = name.find(_WORKTREE_SEPARATOR)
            while offset > 0:
                if count == _MAX_INDEX_ENTRIES:
                    return None
                folders.setdefault(name[:offset], []).append(home / entry.name)
                count += 1
                offset = name.find(_WORKTREE_SEPARATOR, offset + 1)
    return folders


def _worktree_index(home: Path) -> _WorktreeIndex | None:
    with _index_lock:
        try:
            wall = time_ns()
            stat = home.stat()
            stamp = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)
            now = monotonic()
            index = _index_cache.get(home)
            if (index is None or not index.settled or index.stamp != stamp
                    or now >= index.expires_at):
                index = _WorktreeIndex(stamp, now + _REFRESH_SECONDS,
                                       _scan_worktree_folders(home),
                                       abs(wall - stat.st_mtime_ns) > _TICK_NS)
                _index_cache.clear()
                _index_cache[home] = index
                _poll_results.clear()
                _pending_misses.clear()
            return index
        except OSError:
            return None


def _worktree_groups(
    home: Path, encodings: Sequence[str], index: _WorktreeIndex,
) -> Iterator[Iterable[Path]]:
    # Above the cache limit, fall back to an ordered scan for this project.
    # An oversized home can still resolve every transcript.
    for encoding in encodings:
        if index.folders is None:
            yield home.glob(f'{escape(encoding)}{_WORKTREE_SEPARATOR}*')
        else:
            yield index.folders.get(os.path.normcase(encoding), ())


def _first_existing(directories: Iterable[Path], filename: str) -> Path | None:
    for directory in directories:
        path = directory / filename
        try:
            if path.exists():
                return path
        except OSError:
            continue
    return None


def _find_worktree(
    home: Path, encodings: Sequence[str], filename: str, index: _WorktreeIndex,
) -> Path | None:
    for directories in _worktree_groups(home, encodings, index):
        try:
            for directory in directories:
                path = directory / filename
                if path.exists():
                    return path
        except OSError:
            continue
    return None


def _refresh_misses() -> None:
    """Refresh only requested misses, once each, ahead of the next Floor poll."""
    try:
        while True:
            with _index_lock:
                if not _pending_misses:
                    _miss_worker_running.clear()
                    return
                now = monotonic()
                due = min(result.checked_at for result in _pending_misses.values())
                wait = due + _MISS_REFRESH_SECONDS - now
                if wait > 0:
                    _index_lock.wait(wait)
                    continue
                jobs = [(key, result, _index_cache[key[0]])
                        for key, result in _pending_misses.items()
                        if now >= result.checked_at + _MISS_REFRESH_SECONDS]
                for key, _, _ in jobs:
                    del _pending_misses[key]
            for key, result, index in jobs:
                checked_at = monotonic()
                home, _, filename = key
                path = _find_worktree(home, result.encodings, filename, index)
                with _index_lock:
                    if _poll_results.get(key) is result:
                        _poll_results[key] = _PollResult(path, checked_at, result.encodings)
                        if _pending_misses.get(key) is result:
                            del _pending_misses[key]
    except Exception as exc:
        _log(f'[transcript lookup] background miss refresh failed: {exc}')
        with _index_lock:
            _miss_worker_running.clear()


def _queue_miss(key: _PollKey, result: _PollResult) -> None:
    """Called with the index lock held."""
    _pending_misses[key] = result
    if not _miss_worker_running.is_set():
        _miss_worker_running.set()
        try:
            Thread(target=_refresh_misses, name='claude-transcript-misses', daemon=True).start()
        except RuntimeError as exc:
            _miss_worker_running.clear()
            _log(f'[transcript lookup] could not start miss refresh: {exc}')
    _index_lock.notify()


def _poll_worktree(
    home: Path, project_path: str, encodings: Sequence[str], filename: str,
    index: _WorktreeIndex,
) -> Path | None:
    key = (home, project_path, filename)
    checked_at = monotonic()
    with _index_lock:
        result = _poll_results.get(key) if _index_cache.get(home) is index else None
        if result is not None:
            _poll_results.move_to_end(key)
            if result.path is None and checked_at < result.checked_at + _MISS_SECONDS:
                _queue_miss(key, result)
                return None

    if result is not None and result.path is not None:
        if checked_at < result.checked_at + _REFRESH_SECONDS:
            try:
                if result.path.exists():
                    return result.path
            except OSError:
                pass

    path = _find_worktree(home, encodings, filename, index)
    with _index_lock:
        current = _poll_results.get(key)
        if (_index_cache.get(home) is index
                and (current is None or current.checked_at <= checked_at)):
            refreshed = _PollResult(path, checked_at, tuple(encodings))
            _poll_results[key] = refreshed
            _poll_results.move_to_end(key)
            _pending_misses.pop(key, None)
            if len(_poll_results) > _MAX_POLL_RESULTS:
                evicted, _ = _poll_results.popitem(last=False)
                _pending_misses.pop(evicted, None)
            if path is None:
                _queue_miss(key, refreshed)
    return path


def find_transcript(
    home: Path,
    project_path: str,
    session_id: str,
    encode: Callable[[str], Sequence[str]],
    transform_dirs: Callable[[], Iterable[Path]],
    *,
    polling: bool = False,
) -> Path | None:
    """Search project dirs, worktree dirs in encoding order, then transforms."""
    if not re.fullmatch(r'[A-Za-z0-9_-]+', session_id or ''):
        return None
    encodings = encode(project_path)
    if not encodings:
        return None

    filename = f'{session_id}.jsonl'
    direct = _first_existing((home / name for name in encodings), filename)
    if direct is not None:
        return direct
    index = _worktree_index(home)
    if index is not None:
        # Opening or resuming a chat always searches known directories afresh.
        if polling:
            worktree = _poll_worktree(home, project_path, encodings, filename, index)
        else:
            worktree = _find_worktree(home, encodings, filename, index)
        if worktree is not None:
            return worktree
    return _first_existing(transform_dirs(), filename)
