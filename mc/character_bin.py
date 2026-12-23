"""Deleted agent characters, kept for 30 days so a delete can be undone.

A character is a file somebody wrote; until 2026-12-23 one confirm box
unlinked it. Now the delete route moves it here and the Personas panel lists
the bin with a Restore button.

WHERE. One folder beside the global agents folder, `~/.claude/agents-deleted/`,
for both scopes. Not inside `.claude/agents/`: Claude Code reads that tree
recursively, so a binned file would still load. Not inside a project's
`.claude/`: that is often a git repository. Each entry is a folder:

    <UTC stamp>-<name>-<random>/agent.md     the file, byte for byte
    <UTC stamp>-<name>-<random>/entry.json   scope, project, where it stood, when

RETENTION. Entries older than KEEP_DAYS go on the next delete or listing.
Moving a character to another scope is not a delete and does not come here.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from mc import characters as _chars
from mc.atomic_json import write_json_atomic
from mc.core import _log

KEEP_DAYS = 30
_ID_RE = re.compile(r'^\d{8}T\d{6}Z-[A-Za-z0-9_.\-]{1,80}$')


class RestoreError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def bin_dir() -> Path:
    return _chars.GLOBAL_AGENTS_DIR.parent / 'agents-deleted'


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_entry(folder: Path) -> dict[str, Any] | None:
    try:
        rec = json.loads((folder / 'entry.json').read_text(encoding='utf-8'))
        when = datetime.fromisoformat(rec['deleted_at'])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (folder / 'agent.md').is_file():
        return None
    rec['_when'] = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return rec


def _entries() -> list[tuple[Path, dict[str, Any]]]:
    d = bin_dir()
    if not d.is_dir():
        return []
    out = []
    for folder in d.iterdir():
        # Only folders this module named: anything else in there is not ours.
        if folder.is_dir() and _ID_RE.match(folder.name):
            rec = _read_entry(folder)
            if rec is not None:
                out.append((folder, rec))
    return out


def prune() -> int:
    """Empty entries older than KEEP_DAYS. Logged, never raises."""
    cutoff = _now() - timedelta(days=KEEP_DAYS)
    gone = 0
    try:
        for folder, rec in _entries():
            if rec['_when'] <= cutoff:
                shutil.rmtree(folder)
                gone += 1
    except OSError as e:
        _log(f'[characters] bin: could not empty an old entry: {e}')
    if gone:
        _log(f'[characters] bin: emptied {gone} agent(s) deleted more than {KEEP_DAYS} days ago')
    return gone


def discard(scope: str, name: str, project_path: str | None = None,
            project_id: str | None = None) -> str | None:
    """Move a character into the bin. Its entry id, or None if there is none."""
    path = _chars._find_file(scope, name, project_path)
    if path is None:
        return None
    prune()
    now = _now()
    safe = re.sub(r'[^A-Za-z0-9_.\-]', '-', name)[:60]
    entry_id = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{safe}-{uuid.uuid4().hex[:6]}"
    folder = bin_dir() / entry_id
    folder.mkdir(parents=True)
    in_project = scope == 'project'
    try:
        write_json_atomic(folder / 'entry.json', {
            'name': name, 'scope': scope,
            'project_id': project_id if in_project else None,
            'project_path': str(project_path) if in_project else None,
            'rel_path': path.relative_to(_chars._scope_dir(scope, project_path)).as_posix(),
            'deleted_at': now.isoformat(),
        }, ensure_ascii=False, indent=2)
        shutil.move(str(path), str(folder / 'agent.md'))
    except OSError:
        # The original is only gone if the move finished; keep the entry then.
        if path.exists():
            shutil.rmtree(folder, ignore_errors=True)
        raise
    return entry_id


def list_deleted() -> list[dict[str, Any]]:
    """The bin, newest first, without the system prompts."""
    prune()
    out = []
    for folder, rec in sorted(_entries(), key=lambda e: e[1]['_when'], reverse=True):
        char = _chars._read_one(folder / 'agent.md', rec.get('scope') or 'global',
                                rec.get('project_id'), include_body=False) or {}
        out.append({
            'id': folder.name,
            'name': rec.get('name') or '',
            'agent_name': char.get('agent_name') or '',
            'description': char.get('description') or '',
            'scope': rec.get('scope') or 'global',
            'project_id': rec.get('project_id'),
            'deleted_at': rec['_when'].isoformat(),
            'expires_at': (rec['_when'] + timedelta(days=KEEP_DAYS)).isoformat(),
        })
    return out


def restore(entry_id: str) -> dict[str, Any]:
    """Put a deleted character back where it stood. Raises RestoreError:
    404 not in the bin, 409 the name is taken or the project folder is gone."""
    if not _ID_RE.match(entry_id or ''):
        raise RestoreError('that agent is not in the bin', 404)
    folder = bin_dir() / entry_id
    rec = _read_entry(folder)
    if rec is None:
        raise RestoreError('that agent is not in the bin', 404)
    name, scope, project_path = rec.get('name') or '', rec.get('scope') or '', rec.get('project_path')
    if scope == 'project' and not (project_path and Path(project_path).is_dir()):
        raise RestoreError('the project folder it belonged to no longer exists', 409)
    if _chars._find_file(scope, name, project_path) is not None:
        raise RestoreError(f'an agent called {name!r} exists there again; '
                           'delete or move that one first', 409)
    home = _chars._scope_dir(scope, project_path)
    target = home / (rec.get('rel_path') or f'{name}.md')
    if not target.resolve().is_relative_to(home.resolve()):
        raise RestoreError('the bin entry names a place outside the agents folder', 409)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder / 'agent.md'), str(target))
    shutil.rmtree(folder, ignore_errors=True)
    return (_chars._read_one(target, scope, rec.get('project_id'), include_body=False)
            or {'name': name, 'scope': scope})
