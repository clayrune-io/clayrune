"""Discover Codex project folders from the local, read-only rollout history."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from mc.project_import_scan import FolderFilters, ScanHistory, folder_key


def _is_empty_chat_folder(cwd: str) -> bool:
    """Check the chat folder and its generated work and outputs directories."""
    folder = Path(os.path.abspath(cwd))
    date_dir = folder.parent
    if os.path.normcase(date_dir.parent.name) != os.path.normcase('Codex'):
        return False
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date_dir.name):
        return False
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                # The app pre-creates empty work and outputs directories.
                # Keep other entries and any content inside those two directories.
                if entry.name not in ('work', 'outputs') or not entry.is_dir(follow_symlinks=False):
                    return False
                with os.scandir(entry.path) as generated:
                    if next(generated, None) is not None:
                        return False
    except OSError:
        # Keep the folder when its contents cannot be checked.
        return False
    return True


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
    history.skipped['codex_exec'] = 0
    history.skipped['codex_empty_chat'] = 0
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

    for key, folder in folders.items():
        reason = filters.skip_reason(folder.cwd, key)
        if reason is None and not folder.interactive:
            reason = 'codex_exec'
        if reason is None and _is_empty_chat_folder(folder.cwd):
            reason = 'codex_empty_chat'
        if reason:
            history.skipped[reason] += 1
        else:
            history.add(key, folder.cwd, folder.last_activity, folder.count, {'codex'})
    return history
