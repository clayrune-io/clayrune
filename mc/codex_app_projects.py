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
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from mc.codex_sqlite_snapshot import open_snapshot
from mc.core import _log

_DATABASE = '.codex-global-state.sqlite'
_JSON = '.codex-global-state.json'
_LOCAL = 'local-projects'
_ASSIGNMENTS = 'thread-project-assignments'
# Newest first. An app update can leave the older key behind with an older list.
_ACCOUNT_KEYS = ('chatgpt-sidebar-state-v2', 'chatgpt-sidebar-state-v1')


@dataclass
class AppProject:
    name: str
    path: str
    updated: float  # seconds since the epoch, 0 when the app has no date
    project_id: str = ''
    roots: tuple[str, ...] = ()


@dataclass
class AppProjects:
    local: list[AppProject] = field(default_factory=list)
    account: list[str] = field(default_factory=list)
    assignments: dict[str, str] = field(default_factory=dict)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ''


def _local_projects(raw: object) -> list[AppProject]:
    found = []
    for key, item in raw.items() if isinstance(raw, dict) else ():
        if not isinstance(item, dict):
            continue
        name, roots, updated = _text(item.get('name')), item.get('rootPaths'), item.get('updatedAt')
        paths = tuple(_text(root) for root in roots) if isinstance(roots, list) else ()
        path = paths[0] if paths else ''
        if name and path and Path(path).is_absolute():
            stamp = updated / 1000 if isinstance(updated, (int, float)) else 0
            found.append(AppProject(name, path, stamp, _text(item.get('id')) or _text(key),
                                    tuple(root for root in paths if Path(root).is_absolute())))
    return found


def _local_assignments(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {key: project for key, item in raw.items()
            if isinstance(key, str) and isinstance(item, dict) and item.get('projectKind') == 'local'
            and (project := _text(item.get('projectId')))}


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


def _report(message: str) -> None:
    _log(f'[project-import] {message}', flush=True)


def _read_database(path: Path, include_assignments: bool, report: Callable[[str], None]) -> AppProjects:
    with open_snapshot(path) as db:
        wanted = (_LOCAL, *_ACCOUNT_KEYS)
        if include_assignments:
            wanted += (_ASSIGNMENTS,)
        rows = db.execute(
            f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(wanted))})", wanted).fetchall()
    result = AppProjects()
    account: dict[str, dict[str, str]] = {}
    for key, value in rows:  # one row per signed-in owner
        try:
            raw = json.loads(value)
        except (TypeError, ValueError):
            if key != _ASSIGNMENTS:
                raise
            report('Codex app thread assignments are unreadable')
            continue
        if key == _LOCAL:
            result.local += _local_projects(raw)
        elif key == _ASSIGNMENTS:
            result.assignments.update(_local_assignments(raw))
        else:
            account.setdefault(key, {}).update(_account_projects(raw))
    current = next((account[key] for key in _ACCOUNT_KEYS if key in account), {})
    result.account = list(current.values())
    return result


def read_app_projects(state_dir: Path, *, include_assignments: bool = False,
                      report: Callable[[str], None] = _report) -> AppProjects:
    """The app's projects, or an empty list when the app has no readable state."""
    database = state_dir / _DATABASE
    if database.exists():
        try:
            return _read_database(database, include_assignments, report)
        except (OSError, sqlite3.Error, ValueError) as e:
            report(f'could not read the Codex app database: {e}')
    older = state_dir / _JSON  # what the app used before the database
    if older.exists():
        try:
            raw = json.loads(older.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                assignments = _local_assignments(raw.get(_ASSIGNMENTS)) if include_assignments else {}
                return AppProjects(local=_local_projects(raw.get(_LOCAL)), assignments=assignments)
        except (OSError, ValueError) as e:
            report(f'could not read the Codex app state: {e}')
    return AppProjects()
