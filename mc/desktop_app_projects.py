"""Match what the desktop apps show against the import list.

Gives the import list the app's own names, adds app projects that have a folder
but no history yet, and explains every app project that is not in the list. A chat
that was moved into a project is explained too: its first folder is not a project.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from mc.codex_app_projects import AppProjects
from mc.project_import_scan import FolderFilters, ScanHistory, claude_app_home, folder_key


def apply_app_projects(apps: AppProjects, filters: FolderFilters, histories: Iterable[ScanHistory],
                       clayrune_projects: Iterable[dict]) -> tuple[ScanHistory, dict[str, str], list[dict]]:
    """Return (extra folders to list, {folder key: app name}, app projects left out)."""
    known = {key for history in histories for key in history.folders}
    in_clayrune = {folder_key(p['project_path']): p
                   for p in clayrune_projects if p.get('project_path')}
    extra = ScanHistory()
    names: dict[str, str] = {}
    left_out: list[dict] = []
    for project in apps.local:
        key = folder_key(project.path)
        # Asked first: the folder Clayrune runs from is often a project here too.
        if key in in_clayrune:
            registered = in_clayrune[key]
            project_id = registered.get('id') or ''
            left_out.append({'name': project.name, 'path': project.path, 'reason': 'registered',
                             'clayrune_name': registered.get('name') or project_id, 'clayrune_id': project_id})
            continue
        reason = filters.skip_reason(project.path, key)
        if reason:
            left_out.append({'name': project.name, 'path': project.path, 'reason': reason})
            continue
        names.setdefault(key, project.name)
        if key not in known:
            extra.add(key, project.path, project.updated, 0, {'codex'})
    left_out += [{'name': name, 'path': '', 'reason': 'chatgpt_account'} for name in apps.account]
    app_names = {folder_key(p.path): p.name for p in apps.local}
    for chat in (chat for history in histories for chat in history.continued):
        if folder_key(chat.path) in known:
            continue  # also used from Claude Code, so it is in the list
        key = folder_key(chat.into)
        registered = in_clayrune.get(key, {})
        left_out.append({'name': chat.title or Path(chat.path).name, 'path': chat.path, 'reason': 'continued',
                         'into': registered.get('name') or registered.get('id') or app_names.get(key) or Path(chat.into).name})
    return extra, names, left_out


def claude_app_present(home: Path | None = None) -> bool:
    """Whether the Claude desktop app has been used here. It keeps the names on its
    Projects page in the claude.ai account, so there is nothing local to list."""
    return claude_app_home(home if home is not None else Path.home()).is_dir()
