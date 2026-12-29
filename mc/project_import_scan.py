"""Folder filtering and candidate formatting shared by the history scanners."""
from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

MAX_CANDIDATES = 300
_SKIP_REASONS = ('missing', 'registered', 'worktree', 'install_dir', 'home_or_root', 'no_cwd')


def folder_key(path: str) -> str:
    """Compare resolved folders case-insensitively on Windows."""
    try:
        normalized = str(Path(path).resolve())
    except (OSError, RuntimeError, ValueError):
        normalized = path
    return os.path.normcase(normalized)


def is_agent_worktree(path: str) -> bool:
    """Match a Clayrune agent worktree anywhere in either path spelling."""
    parts = re.split(r'[\\/]+', path.lower())
    return ('.clayrune', 'agents') in zip(parts, parts[1:])


class FolderFilters:
    def __init__(self, *, registered_paths: Iterable[str] = (),
                 app_dir: Path | None = None, home: Path | None = None,
                 allow_install_dir: bool = False):
        self.registered = {folder_key(p) for p in registered_paths if p}
        self.home = folder_key(str(home if home is not None else Path.home()))
        self.app_dir = None if allow_install_dir else app_dir

    def skip_reason(self, path: str, key: str) -> str | None:
        from mc.core import path_is_within

        if is_agent_worktree(path) or is_agent_worktree(key):
            return 'worktree'
        if not os.path.isdir(path):
            return 'missing'
        if key == self.home or Path(key).parent == Path(key):
            return 'home_or_root'
        if self.app_dir is not None and path_is_within(path, self.app_dir):
            return 'install_dir'
        if key in self.registered:
            return 'registered'
        return None


@dataclass
class FolderActivity:
    path: str
    timestamp: float
    session_count: int
    sources: set[str]


@dataclass
class ScanHistory:
    folders: dict[str, FolderActivity] = field(default_factory=dict)
    skipped: Counter[str] = field(default_factory=lambda: Counter(dict.fromkeys(_SKIP_REASONS, 0)))

    def add(self, key: str, path: str, timestamp: float, count: int, sources: set[str]) -> None:
        prior = self.folders.get(key)
        if prior is None:
            self.folders[key] = FolderActivity(path, timestamp, count, sources.copy())
        else:
            prior.timestamp = max(prior.timestamp, timestamp)
            prior.session_count += count
            prior.sources.update(sources)


def _unique_id(name: str, taken: set[str]) -> str:
    base = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_') or 'project'
    candidate, n = base, 2
    while candidate in taken:
        candidate = f'{base}_{n}'
        n += 1
    taken.add(candidate)
    return candidate


def scan_result(histories: Iterable[ScanHistory], registered_ids: Iterable[str]) -> dict:
    combined = ScanHistory()
    for history in histories:
        combined.skipped.update(history.skipped)
        for key, c in history.folders.items():
            combined.add(key, c.path, c.timestamp, c.session_count, c.sources)

    ordered = sorted(combined.folders.values(), key=lambda c: (-c.timestamp, c.path))
    taken = set(registered_ids)
    candidates = []
    for c in ordered[:MAX_CANDIDATES]:
        name = Path(c.path).name or c.path
        candidates.append({
            'path': c.path, 'name': name, 'id': _unique_id(name, taken),
            'last_activity': datetime.fromtimestamp(c.timestamp, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'session_count': c.session_count, 'sources': sorted(c.sources),
        })
    return {'candidates': candidates, 'total': len(ordered),
            'truncated': len(ordered) > len(candidates), 'skipped': dict(combined.skipped)}
