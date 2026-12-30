"""Account for local transcripts without opening excluded history."""
from __future__ import annotations

import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Callable, Iterator

from mc import agent_runtime, locations, transform_sandbox
from mc.codex_projects_scan import _rollouts
from mc.codex_project_catalog import read_catalog
from mc.codex_project_membership import is_codex_helper_opening, recorded_helper
from mc.codex_threads import CodexThread
from mc.helper_chat_openings import is_helper_opening
from mc.project_compose_cache import ComposeCache
from mc.project_compose_cards import ChatCard, ScanCancelled, read_card
from mc.project_import_scan import encode_claude_path, is_agent_worktree

_CODEX_ID = re.compile(r'([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\.jsonl(?:\.zst)?$', re.I)
_CLAUDE_WORKTREE = '--clayrune-agents-'


@dataclass(frozen=True)
class Chat:
    id: str
    engine: str
    card: ChatCard
    recorded_folder: str = ''
    error: str = ''


@dataclass(frozen=True)
class ScanProgress:
    phase: str
    completed: int
    total: int | None


@dataclass
class Inventory:
    chats: dict[str, Chat] = field(default_factory=dict)
    excluded: Counter[str] = field(default_factory=Counter)
    errors: Counter[str] = field(default_factory=Counter)
    duplicates: int = 0
    files_read: int = 0
    cache_hits: int = 0

    @property
    def total(self) -> int:
        return len(self.chats) + sum(self.excluded.values())


@dataclass(frozen=True)
class _Source:
    path: Path
    engine: str
    id: str
    excluded: str = ''

    @property
    def key(self) -> str:
        return f'{self.engine}:{self.id}'


def _claude_files(root: Path) -> Iterator[_Source]:
    if not root.exists():
        return
    transforms = encode_claude_path(str(locations.legacy_clayrune_home() / transform_sandbox.NEUTRAL_DIRNAME)).lower()
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.is_symlink():
            continue
        name = folder.name.lower()
        worktree = _CLAUDE_WORKTREE in name
        # Helper files have their own IDs. They still count, including nested
        # subagents in an excluded workspace, without opening their contents.
        for path in agent_runtime.iter_transcript_files_in_dir(folder):
            if path.is_symlink():
                continue
            reason = ('worktree' if worktree else 'helper'
                      if name == transforms or path.parent != folder or path.name.startswith('agent-') else '')
            yield _Source(path, 'claude', path.stem, reason)


def _codex_files(root: Path, threads: dict[str, CodexThread]) -> Iterator[_Source]:
    archive = root.parent / 'archived_sessions'
    for paths in (_rollouts(root), sorted(archive.glob('rollout-*.jsonl')),
                  sorted(archive.glob('rollout-*.jsonl.zst'))):
        for path in paths:
            if path.is_symlink():
                continue
            match = _CODEX_ID.search(path.name)
            thread_id = match[1].lower() if match else path.name.removesuffix('.zst').removesuffix('.jsonl')
            thread = threads.get(thread_id)
            reason = ('worktree' if thread and is_agent_worktree(thread.cwd) else
                      'helper' if recorded_helper(thread) else '')
            yield _Source(path, 'codex', thread_id, reason)


def _discover(result: Inventory, claude_root: Path, codex_root: Path,
              threads: dict[str, CodexThread], incognito: dict[str, str] | None,
              cancelled: Callable[[], bool], progress: Callable[[ScanProgress], None]) -> list[_Source]:
    sources: dict[str, _Source] = {}
    scanned = 0
    for engine, discover in (('claude', _claude_files(claude_root)),
                             ('codex', _codex_files(codex_root, threads))):
        try:
            for source in discover:
                if cancelled():
                    raise ScanCancelled
                if scanned % 256 == 0:
                    progress(ScanProgress('discover', scanned, None))
                scanned += 1
                if source.key in sources:
                    result.duplicates += 1
                    continue
                sources[source.key] = source
        except OSError:
            result.errors[f'{engine}_discovery'] += 1
    included = []
    for source in sources.values():
        reason = source.excluded
        if incognito is None or source.id in incognito:
            reason = 'incognito_registry_unavailable' if incognito is None else 'incognito'
        if reason:
            result.excluded[reason] += 1
        else:
            included.append(source)
    return included


def _read(source: _Source, cancelled: Callable[[], bool]) -> tuple[ChatCard, str]:
    try:
        return read_card(source.path, source.engine, cancelled), ''
    except ScanCancelled:
        raise
    except Exception as exc:  # the runtime's compressed reader has backend-specific errors
        return ChatCard(), f'unreadable:{type(exc).__name__}'


def _signature(path: Path) -> str:
    info = path.stat()
    return f'{os.path.abspath(path)}\n{info.st_size}\n{info.st_mtime_ns}'


def inventory(*, claude_root: Path | None = None, codex_root: Path | None = None,
              cache: ComposeCache | None = None, cancelled: Callable[[], bool] = lambda: False,
              progress: Callable[[ScanProgress], None] = lambda update: None) -> Inventory:
    """Return one row per eligible chat, plus separate counts for exclusions."""
    claude_root = claude_root if claude_root is not None else agent_runtime._CLAUDE_HOME
    codex_root = codex_root if codex_root is not None else agent_runtime._CODEX_HOME
    threads = read_catalog(codex_root.parent).threads
    result = Inventory()
    candidates = _discover(result, claude_root, codex_root, threads,
                           agent_runtime._load_incognito_registry(), cancelled, progress)
    completed = 0
    total = len(candidates)

    def record(source: _Source, card: ChatCard, error: str) -> None:
        nonlocal completed
        thread = threads.get(source.id) if source.engine == 'codex' else None
        if card.excluded:
            result.excluded[card.excluded] += 1
        elif card.first and (is_codex_helper_opening if source.engine == 'codex' else is_helper_opening)(card.first[0]):
            result.excluded['helper'] += 1
        else:
            result.chats[source.key] = Chat(source.key, source.engine, card, thread.cwd if thread else '', error)
        completed += 1
        progress(ScanProgress('read', completed, total))

    progress(ScanProgress('read', 0, total))
    pending = iter(candidates)
    with ThreadPoolExecutor(max_workers=4) as readers:
        while batch := list(islice(pending, 32)):
            queued = []
            for source in batch:
                if cancelled():
                    raise ScanCancelled
                try:
                    stamp = _signature(source.path)
                    if source.engine == 'codex':
                        stamp += '\ncodex-card-v3'
                except OSError as exc:
                    record(source, ChatCard(), f'unreadable:{type(exc).__name__}')
                    continue
                cached = cache.card(source.key, stamp) if cache is not None else None
                if cached is None:
                    queued.append((source, stamp, readers.submit(_read, source, cancelled)))
                else:
                    result.cache_hits += 1
                    record(source, cached, '')
            for source, stamp, future in queued:
                card, error = future.result()
                if cancelled():
                    raise ScanCancelled
                result.files_read += 1
                record(source, card, error)
                if cache is not None and not error:
                    cache.save_card(source.key, stamp, card)
                if cache is not None and result.files_read % 256 == 0:
                    cache.checkpoint()
    return result
