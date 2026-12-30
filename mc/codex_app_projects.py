"""The project list the ChatGPT/Codex desktop app shows, read from its local state.

The app names a project itself, so the folder name is not always what the user
sees there. Its sidebar mixes two kinds:
  * local projects, which have a name and one or more folders on this computer;
  * ChatGPT account projects, which have a name and no folder.
Only the first kind can become a Clayrune project. The second is returned as
names so the import window can say why they are missing.

Nothing is opened inside `~/.codex`: SQLite may create or change files next to a
database it opens, so the database is copied out and the copy is read.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from mc.core import _log

_DATABASE = '.codex-global-state.sqlite'
_JSON = '.codex-global-state.json'
_LOCAL = 'local-projects'
# Newest first. An app update can leave the older key behind with an older list.
_ACCOUNT_KEYS = ('chatgpt-sidebar-state-v2', 'chatgpt-sidebar-state-v1')


@dataclass
class AppProject:
    name: str
    path: str
    updated: float  # seconds since the epoch, 0 when the app has no date


@dataclass
class AppProjects:
    local: list[AppProject] = field(default_factory=list)
    account: list[str] = field(default_factory=list)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ''


def _local_projects(raw: object) -> list[AppProject]:
    found = []
    for item in raw.values() if isinstance(raw, dict) else ():
        if not isinstance(item, dict):
            continue
        name, roots, updated = _text(item.get('name')), item.get('rootPaths'), item.get('updatedAt')
        # The first root is the project's own folder. Later ones are folders it may also read.
        path = _text(roots[0]) if isinstance(roots, list) and roots else ''
        if name and path and Path(path).is_absolute():
            stamp = updated / 1000 if isinstance(updated, (int, float)) else 0
            found.append(AppProject(name, path, stamp))
    return found


def _account_projects(raw: object) -> dict[str, str]:
    """{project id: name} over every signed-in account in one sidebar record."""
    names: dict[str, str] = {}
    for account in raw.values() if isinstance(raw, dict) else ():
        for group in ('pinnedProjects', 'projects'):
            items = account.get(group) if isinstance(account, dict) else None
            for item in items if isinstance(items, list) else ():
                name = _text(item.get('name')) if isinstance(item, dict) else ''
                if name:
                    names.setdefault(_text(item.get('id')) or name, name)
    return names


def _read_database(path: Path) -> AppProjects:
    with TemporaryDirectory(prefix='clayrune-codex-') as temp:
        copy = Path(temp) / 'state.sqlite'
        shutil.copyfile(path, copy)
        wal = path.with_name(path.name + '-wal')
        if wal.exists():
            shutil.copyfile(wal, copy.with_name(copy.name + '-wal'))
        with closing(sqlite3.connect(copy)) as db:
            wanted = (_LOCAL, *_ACCOUNT_KEYS)
            rows = db.execute(
                f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(wanted))})", wanted).fetchall()
    result = AppProjects()
    account: dict[str, dict[str, str]] = {}
    for key, value in rows:  # one row per signed-in owner
        raw = json.loads(value)
        if key == _LOCAL:
            result.local += _local_projects(raw)
        else:
            account.setdefault(key, {}).update(_account_projects(raw))
    current = next((account[key] for key in _ACCOUNT_KEYS if key in account), {})
    result.account = list(current.values())
    return result


def read_app_projects(state_dir: Path) -> AppProjects:
    """The app's projects, or an empty list when the app has no readable state."""
    database = state_dir / _DATABASE
    if database.exists():
        try:
            return _read_database(database)
        except (OSError, sqlite3.Error, ValueError) as e:
            _log(f'[project-import] could not read the Codex app database: {e}', flush=True)
    older = state_dir / _JSON  # what the app used before the database
    if older.exists():
        try:
            raw = json.loads(older.read_text(encoding='utf-8'))
            return AppProjects(_local_projects(raw.get(_LOCAL) if isinstance(raw, dict) else None))
        except (OSError, ValueError) as e:
            _log(f'[project-import] could not read the Codex app state: {e}', flush=True)
    return AppProjects()
