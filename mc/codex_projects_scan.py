"""Discover Codex project folders from the local, read-only rollout history."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from mc.codex_threads import read_threads
from mc.project_import_scan import ContinuedChat, FolderFilters, ScanHistory, folder_key


def _is_chat_folder(cwd: str) -> bool:
    """`Codex/<date>/<slug>`: what the app makes for a chat started outside a project."""
    date_dir = Path(os.path.abspath(cwd)).parent
    return (os.path.normcase(date_dir.parent.name) == os.path.normcase('Codex')
            and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date_dir.name) is not None)


def _is_empty(cwd: str) -> bool:
    """Whether a chat folder and its generated work and outputs directories hold nothing."""
    try:
        with os.scandir(cwd) as entries:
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
    title: str = ''        # of the latest chat that has one
    title_at: float = -1.0
    moved_to: str = ''     # where a chat that started here went on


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
    root = codex_home if codex_home is not None else _CODEX_HOME
    threads = read_threads(root.parent)

    def folder_for(cwd: str, timestamp: float) -> tuple[str, _FolderSessions]:
        if cwd not in keys:
            keys[cwd] = folder_key(cwd)
        return keys[cwd], folders.setdefault(keys[cwd], _FolderSessions(cwd, timestamp))

    for rollout in _rollouts(root):
        timestamp, meta = read_codex_rollout_meta(rollout)
        started = meta.get('cwd')
        if not isinstance(started, str) or not Path(started).is_absolute():
            history.skipped['no_cwd'] += 1
            continue
        thread = threads.get(meta.get('id') or '')
        cwd = thread.cwd if thread and Path(thread.cwd).is_absolute() else started
        key, folder = folder_for(cwd, timestamp)
        if cwd != started:
            start_key, start = folder_for(started, timestamp)
            if start_key != key:
                start.moved_to = cwd
        if isinstance(meta.get('source'), dict):
            continue  # a reviewer or helper Codex started inside another chat
        folder.last_activity = max(folder.last_activity, timestamp)
        folder.count += 1
        if thread and thread.title and timestamp > folder.title_at:
            folder.title, folder.title_at = thread.title, timestamp
        originator = meta.get('originator')
        scripted = originator == 'codex_exec' or (not originator and meta.get('source') == 'exec')
        folder.interactive |= not scripted

    for key, folder in folders.items():
        reason = filters.skip_reason(folder.cwd, key)
        chat = _is_chat_folder(folder.cwd)
        if reason is None and chat and _is_empty(folder.cwd):
            reason = 'codex_empty_chat'
        if reason is None and chat and folder.moved_to and filters.skip_reason(
                folder.moved_to, folder_key(folder.moved_to)) in (None, 'registered'):
            history.continued.append(ContinuedChat(folder.cwd, folder.title, folder.moved_to))
            continue
        if reason is None and not folder.count and folder.moved_to:
            continue  # nothing is left here: every chat is counted in the folder it moved to
        if reason is None and not folder.interactive:
            reason = 'codex_exec'
        if reason:
            history.skipped[reason] += 1
        else:
            history.add(key, folder.cwd, folder.last_activity, folder.count, {'codex'},
                        folder.title, folder.title if chat else '')
    return history
