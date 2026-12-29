"""Discover Codex project folders from the local, read-only rollout history."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from tempfile import gettempdir
from typing import Iterator

from mc.core import path_is_within
from mc.project_import_scan import FolderFilters, ScanHistory, folder_key


@dataclass
class _FolderSessions:
    cwd: str
    last_activity: float
    count: int = 0
    interactive: bool = False


def _rollouts(root: Path) -> Iterator[Path]:
    """List one file per rollout and surface errors opening a history directory."""
    try:
        years = list(root.iterdir())
    except FileNotFoundError:
        return
    days = [p for p in years if p.is_dir()]
    for _ in range(2):
        days = [p for parent in days for p in parent.iterdir() if p.is_dir()]
    for day in days:
        files: dict[str, Path] = {}
        for path in day.iterdir():
            name = path.name
            if not name.startswith('rollout-'):
                continue
            if name.endswith('.jsonl.zst'):
                files.setdefault(name.removesuffix('.zst'), path)
            elif name.endswith('.jsonl'):
                files[name] = path
        yield from files.values()


def scan_history(filters: FolderFilters, *, codex_home: Path | None = None) -> ScanHistory:
    from mc.agent_runtime import _CODEX_HOME, read_codex_rollout_meta

    history = ScanHistory()
    history.skipped.update({'temp': 0, 'codex_exec': 0})
    folders: dict[str, _FolderSessions] = {}
    keys: dict[str, str] = {}
    for rollout in _rollouts(codex_home if codex_home is not None else _CODEX_HOME):
        timestamp, meta = read_codex_rollout_meta(rollout)
        cwd = meta.get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            history.skipped['no_cwd'] += 1
            continue
        if cwd not in keys:
            keys[cwd] = folder_key(cwd)
        key = keys[cwd]
        folder = folders.setdefault(key, _FolderSessions(cwd, timestamp))
        folder.last_activity = max(folder.last_activity, timestamp)
        folder.count += 1
        originator = meta.get('originator')
        scripted = originator == 'codex_exec' or (not originator and meta.get('source') == 'exec')
        folder.interactive |= not scripted

    temp_dir = gettempdir()
    for key, folder in folders.items():
        reason = filters.skip_reason(folder.cwd, key)
        if reason is None:
            if path_is_within(folder.cwd, temp_dir):
                reason = 'temp'
            elif not folder.interactive:
                reason = 'codex_exec'
        if reason:
            history.skipped[reason] += 1
        else:
            history.add(key, folder.cwd, folder.last_activity, folder.count, {'codex'})
    return history
