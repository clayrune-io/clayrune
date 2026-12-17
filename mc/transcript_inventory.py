"""Share Claude transcript file metadata within a conversation read."""

import os
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Callable, ParamSpec, TypeVar


Inventory = tuple[tuple[Path, float, int], ...]
_inventories: ContextVar[dict[tuple[Path, tuple[str, ...]], Inventory] | None] = ContextVar(
    'transcript_inventories', default=None)
_P = ParamSpec('_P')
_T = TypeVar('_T')


def share_inventory(read: Callable[_P, _T]) -> Callable[_P, _T]:
    @wraps(read)
    def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        token = _inventories.set({})
        try:
            return read(*args, **kwargs)
        finally:
            _inventories.reset(token)
    return wrapped


def claude_files(home: Path, encodings: tuple[str, ...]) -> Inventory:
    inventories = _inventories.get()
    if inventories is None:
        return _scan(home, encodings)
    key = (home, encodings)
    if key not in inventories:
        inventories[key] = _scan(home, encodings)
    return inventories[key]


def _scan(home: Path, encodings: tuple[str, ...]) -> Inventory:
    if not encodings:
        return ()
    try:
        worktrees = sorted(path.name for path in home.iterdir())
    except OSError:
        worktrees = []
    directories = list(encodings)
    for encoding in encodings:
        prefix = os.path.normcase(f'{encoding}--clayrune-agents-')
        directories.extend(name for name in worktrees if os.path.normcase(name).startswith(prefix))

    files: list[tuple[Path, float, int]] = []
    seen: set[str] = set()
    for directory in directories:
        try:
            with os.scandir(home / directory) as entries:
                for entry in entries:
                    if entry.name in seen or not os.path.normcase(entry.name).endswith('.jsonl'):
                        continue
                    try:
                        stat = entry.stat()
                    except OSError:
                        continue
                    seen.add(entry.name)
                    files.append((Path(entry.path), stat.st_mtime, stat.st_size))
        except OSError:
            continue
    return tuple(files)
