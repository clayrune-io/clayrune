"""Folder filtering and candidate formatting shared by the history scanners."""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import gettempdir
from typing import Iterable, Mapping

from mc import locations
from mc.media_path_safety import has_network_or_device_prefix

MAX_CANDIDATES = 300
_SKIP_REASONS = ('missing', 'registered', 'worktree', 'install_dir', 'home_or_root', 'no_cwd',
                 'clayrune_data', 'temp', 'claude_working', 'system_dir')


def encode_claude_path(path: str) -> str:
    """Claude Code's transcript directory name for a workspace path."""
    return re.sub(r'[^A-Za-z0-9]', '-', path)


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


def is_codex_chat_folder(path: str) -> bool:
    """`Codex/<date>/<slug>`: the folder created for a chat outside a project."""
    date_dir = Path(os.path.abspath(path)).parent
    return (os.path.normcase(date_dir.parent.name) == os.path.normcase('Codex')
            and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date_dir.name) is not None)


def claude_app_home(home: Path) -> Path:
    if sys.platform == 'win32':
        appdata = os.environ.get('APPDATA')
        return (Path(appdata) if appdata else home / 'AppData' / 'Roaming') / 'Claude'
    if sys.platform == 'darwin':
        return home / 'Library' / 'Application Support' / 'Claude'
    return home / '.config' / 'Claude'


class FolderFilters:
    def __init__(self, *, registered_paths: Iterable[str] = (),
                 app_dir: Path | None = None, home: Path | None = None,
                 allow_install_dir: bool = False):
        home = home if home is not None else Path.home()
        self.registered = {folder_key(p) for p in registered_paths if p}
        self.home = folder_key(str(home))
        self.app_dir = None if allow_install_dir else app_dir
        claude_app = claude_app_home(home)
        excluded = {
            locations.legacy_clayrune_home(home): 'clayrune_data',
            Path(gettempdir()): 'temp',
            claude_app / 'scratch-workspaces': 'claude_working',
            claude_app / 'local-agent-mode-sessions': 'claude_working',
        }
        if sys.platform == 'win32' and (system_root := os.environ.get('SystemRoot')):
            excluded[Path(system_root)] = 'system_dir'
        if os.environ.get('CLAYRUNE_HOME'):
            excluded[locations.clayrune_home()] = 'clayrune_data'
        self._excluded = {
            Path(path): reason
            for root, reason in excluded.items()
            for path in (os.path.normcase(str(root)), folder_key(str(root)))
        }
        self._encoded_excluded = tuple(encode_claude_path(str(p)).lower() for p in self._excluded)

    def might_be_excluded(self, transcript_dir_name: str) -> bool:
        name = transcript_dir_name.lower()
        return any(name == prefix or name.startswith(prefix + '-') for prefix in self._encoded_excluded)

    def excluded_reason(self, path: str, key: str) -> str | None:
        original = Path(os.path.abspath(path))
        resolved = Path(key)
        for root, reason in self._excluded.items():
            if original.is_relative_to(root) or resolved.is_relative_to(root):
                return reason
        return None

    def grouping_folder(self, path: str) -> tuple[str, str | None]:
        """Return a folder key and the reason it is unsuitable for folder grouping."""
        folder = Path(path)
        if (not path or '\x00' in path or has_network_or_device_prefix(path)
                or not folder.is_absolute()):
            return '', 'invalid'
        key = folder_key(path)
        reason = self.excluded_reason(path, key)
        if reason is None:
            if key == self.home or folder.parent == folder:
                reason = 'home_or_root'
            elif is_codex_chat_folder(path):
                reason = 'chat_folder'
        return key, reason

    def skip_reason(self, path: str, key: str) -> str | None:
        from mc.core import path_is_within

        if is_agent_worktree(path) or is_agent_worktree(key):
            return 'worktree'
        excluded = self.excluded_reason(path, key)
        if excluded:
            return excluded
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
    about: str = ''   # what the latest chat was about
    name: str = ''    # for a folder an app made for one chat: that chat's title


@dataclass
class ContinuedChat:
    """A chat that left the folder an app made for it and went on in `into`."""
    path: str
    title: str
    into: str


@dataclass
class ScanHistory:
    folders: dict[str, FolderActivity] = field(default_factory=dict)
    continued: list[ContinuedChat] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=lambda: Counter(dict.fromkeys(_SKIP_REASONS, 0)))

    def add(self, key: str, path: str, timestamp: float, count: int, sources: set[str],
            about: str = '', name: str = '') -> None:
        prior = self.folders.get(key)
        if prior is None:
            self.folders[key] = FolderActivity(path, timestamp, count, sources.copy(), about, name)
        else:
            if about and (timestamp > prior.timestamp or not prior.about):
                prior.about = about
            prior.name = prior.name or name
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


def scan_result(histories: Iterable[ScanHistory], registered_ids: Iterable[str],
                names: Mapping[str, str] | None = None) -> dict:
    """Merge the histories. `names` maps a folder key to the name a desktop app shows for it."""
    names = names or {}
    combined = ScanHistory()
    chat_titles: dict[str, str] = {}
    for history in histories:
        chat_titles.update({folder_key(c.path): c.title for c in history.continued})
        combined.skipped.update(history.skipped)
        for key, c in history.folders.items():
            combined.add(key, c.path, c.timestamp, c.session_count, c.sources, c.about, c.name)

    ordered = sorted(combined.folders.items(), key=lambda item: (-item[1].timestamp, item[1].path))
    taken = set(registered_ids)
    candidates = []
    for key, c in ordered[:MAX_CANDIDATES]:
        name = names.get(key) or c.name or chat_titles.get(key) or Path(c.path).name or c.path
        candidates.append({
            'path': c.path, 'name': name, 'id': _unique_id(name, taken),
            'last_activity': datetime.fromtimestamp(c.timestamp, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'session_count': c.session_count, 'sources': sorted(c.sources),
            'about': '' if c.about == name else c.about, 'single_chat': bool(c.name) and key not in names,
        })
    return {'candidates': candidates, 'total': len(ordered),
            'truncated': len(ordered) > len(candidates), 'skipped': dict(combined.skipped)}
