"""Locate Claude transcripts without relisting the projects root on each poll."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from glob import escape
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic


_WORKTREE_SEPARATOR = '--clayrune-agents-'
_MAX_INDEX_ENTRIES = 32_768
# Backstop for a directory whose timestamp did not reflect a membership change.
_REFRESH_SECONDS = 30


@dataclass(frozen=True)
class _WorktreeIndex:
    stamp: tuple[int, int, int, int]
    expires_at: float
    folders: dict[str, list[Path]] | None


# Keep only the most recently indexed home.
_index_cache: dict[Path, _WorktreeIndex] = {}
_index_lock = Lock()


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


def _worktree_groups(home: Path, encodings: Sequence[str]) -> Iterator[Iterable[Path]]:
    with _index_lock:
        try:
            stat = home.stat()
            stamp = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)
            now = monotonic()
            index = _index_cache.get(home)
            if index is None or index.stamp != stamp or now >= index.expires_at:
                index = _WorktreeIndex(stamp, now + _REFRESH_SECONDS,
                                       _scan_worktree_folders(home))
                _index_cache.clear()
                _index_cache[home] = index
            folders = index.folders
        except OSError:
            return

    # Above the cache limit, fall back to an ordered scan for this project.
    # An oversized home can still resolve every transcript.
    for encoding in encodings:
        if folders is None:
            yield home.glob(f'{escape(encoding)}{_WORKTREE_SEPARATOR}*')
        else:
            yield folders.get(os.path.normcase(encoding), ())


def _first_existing(directories: Iterable[Path], filename: str) -> Path | None:
    for directory in directories:
        path = directory / filename
        try:
            if path.exists():
                return path
        except OSError:
            continue
    return None


def find_transcript(
    home: Path,
    project_path: str,
    session_id: str,
    encode: Callable[[str], Sequence[str]],
    transform_dirs: Callable[[], Iterable[Path]],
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
    # The index stores folder names only. Files can appear, disappear or take
    # precedence within a known folder without changing the root timestamp.
    for directories in _worktree_groups(home, encodings):
        try:
            for directory in directories:
                path = directory / filename
                if path.exists():
                    return path
        except OSError:
            continue
    return _first_existing(transform_dirs(), filename)
