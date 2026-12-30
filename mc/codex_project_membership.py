"""Select the desktop conversations that belong in an ordinary project list."""
from __future__ import annotations

import json
from collections.abc import Generator, Mapping
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from html import unescape
from pathlib import Path

from mc.codex_app_projects import AppProject, AppProjects
from mc.codex_threads import CodexThread, _plain
from mc.core import _log
from mc.helper_chat_openings import is_helper_opening
from mc.project_import_about import title_text
from mc.project_import_scan import FolderFilters, folder_key

_REVIEW_OPENING = 'The following is the Codex agent history added since your last approval'


class ProjectMembership:
    def __init__(self, apps: AppProjects, *, filters: FolderFilters | None = None):
        filters = filters or FolderFilters()
        self.projects = {p.project_id: p for p in apps.local if p.project_id}
        self.assignments = apps.assignments
        self.key = lru_cache(maxsize=8192)(folder_key)
        self._grouping_folder = lru_cache(maxsize=8192)(filters.grouping_folder)
        self.by_root: dict[str, set[str]] = {}
        for project in self.projects.values():
            for root in project.roots or (project.path,):
                key, reason = self._grouping_folder(_plain(root))
                if reason is None:
                    self.by_root.setdefault(key, set()).add(project.project_id)

    def project_for(self, thread_id: str, key: str) -> AppProject | None:
        """Preserve the specific assignment even when two projects share a root."""
        project = self.projects.get(self.assignments.get(thread_id, ''))
        if project is not None:
            return project
        owners = self.by_root.get(key, set())
        if len(owners) == 1:
            return self.projects[next(iter(owners))]
        return None

    def listing_folder(self, thread_id: str, thread: CodexThread | None, original: str) -> str:
        current = thread.cwd if thread is not None and thread.cwd else original
        key = self.key(current) if current else ''
        if key in self.by_root and self._grouping_folder(current)[1] is not None:
            key = ''
        project = self.project_for(thread_id, key)
        return _plain(project.path) if project is not None else current


def codex_subagent_source(source: object) -> bool:
    if isinstance(source, str) and source.startswith('{'):
        try:
            source = json.loads(source)
        except ValueError:
            return False
    return isinstance(source, dict) and 'subagent' in source


def recorded_helper(thread: CodexThread | None, source: object = None) -> bool:
    return (codex_subagent_source(source) or thread is not None and (
        thread.spawned or thread.thread_source in {'guardian_review', 'subagent'}
        or codex_subagent_source(thread.source)
    ))


def recorded_exclusion(thread: CodexThread | None, meta: Mapping) -> str:
    """Use durable helper and spawn metadata before inspecting any messages."""
    rollout_source = meta.get('source')
    source = (thread.source if thread is not None else '') or rollout_source
    originator = (thread.originator if thread is not None else '') or meta.get('originator')
    if thread is not None and thread.archived:
        return 'archived'
    if recorded_helper(thread, rollout_source):
        return 'helper'
    if originator == 'codex_exec' or (not originator and source == 'exec'):
        return 'codex_exec'
    return ''


def is_codex_helper_opening(text: str) -> bool:
    return text.lstrip().startswith(_REVIEW_OPENING) or is_helper_opening(text)


def rollout_user_texts(path: Path) -> Generator[str, None, None]:
    """Yield user messages with the same preamble handling as existing Clayrune rows."""
    from mc.agent_runtime import (
        _strip_codex_system_prefix, conversation_label_text, is_nonuser_message, open_codex_rollout,
    )

    with open_codex_rollout(path) as handle:
        for line in handle:
            if '"response_item"' not in line or '"user"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict) or record.get('type') != 'response_item':
                continue
            payload = record.get('payload')
            if not isinstance(payload, dict) or payload.get('type') != 'message' or payload.get('role') != 'user':
                continue
            blocks = payload.get('content')
            if not isinstance(blocks, list):
                continue
            text = ' '.join(str(block['text']).strip() for block in blocks
                            if isinstance(block, dict) and block.get('text')).strip()
            clean = conversation_label_text(_strip_codex_system_prefix(text))
            if clean and not is_nonuser_message(clean):
                yield clean


def desktop_title(thread: CodexThread | None, first: str) -> str:
    if thread is None:
        return title_text(unescape(first))
    return (title_text(unescape(thread.title), recorded=True) or title_text(unescape(thread.opener))
            or title_text(unescape(first)) or ('New chat' if thread.thread_source == 'user' else ''))


def first_desktop_opening(path: Path) -> str:
    try:
        with closing(rollout_user_texts(path)) as texts:
            return next((text for text in texts if title_text(unescape(text))), '')
    except Exception as exc:
        _log(f'[codex catalog] could not read opening for {path.name}: {exc}', flush=True)
        return ''


@dataclass(frozen=True)
class RolloutRow:
    first: str
    last: str
    opening: str
    turns: int


def read_rollout_row(path: Path) -> RolloutRow:
    first, last, opening, turns = '', '', '', 0
    try:
        for text in rollout_user_texts(path):
            first = first or text
            last = text
            if not opening and title_text(unescape(text)):
                opening = text[:4000]
            turns += 1
    except Exception as exc:
        _log(f'[codex] conversation rollout read failed: {exc}', flush=True)
    return RolloutRow(first[:300], last[:300], opening, turns)
