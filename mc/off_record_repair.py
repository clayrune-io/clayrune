"""Keep the off-the-record registry whole across a lost file and a restore.

The registry (~/.clayrune/incognito_sessions.json) says which conversations
memory may never ingest. Two things can take marks out of it without anyone
choosing to: the file is deleted, or a backup / restore point from an earlier
day is put back over the machine. Neither may put a conversation back on the
record. The registry shrinks through "Keep on the record" and "Undo forget"
and through nothing else.

Three owners can rebuild a mark, and this module is where they meet:

  * an agent-log row that carries its own marker (`incognito` / `off_record`,
    mc/off_record.py);
  * a forget record that was not undone (its manifest is the conversation's
    tombstone, mc/conversation_forget.py);
  * the registry inside a backup archive, which a restore MERGES into the
    live one instead of copying over it (`merge_archived_registry`).

`rebuild_marks()` is cheap (one agent-log read per project).
`stamp_signal_ids()` copies each session's transcript ids from its agent-log
rows onto the Distiller's stored signals, while the rows are still in the
capped log: a later Forget of that conversation then finds its signals by
id (mc/conversation_forget_signals.py).
`after_restore()` rebuilds the marks and then re-applies every tombstone,
because a restore also brings back the log lines, notes, artifacts, signals
and unmarked rows a forget had removed. It runs after a backup restore, a
project import and a restore-point rollback, AND at every server start
(before anything reads a transcript): a restore run with the server down
(tools/clayrune-backup.py restore, a hand-copied file) has no route to call
it, and the next start is the first code that can. Re-applying is idempotent
and exact: it removes what an id or a recorded fingerprint names, and never
matches a title, a date or a filename (mc/conversation_forget_exact.py).
"""

import json
from pathlib import Path

from mc import conversation_forget as _forget
from mc import conversation_forget_signals as _signals
from mc import incognito_registry as _incognito_registry
from mc import off_record as _off_record
from mc.core import _log

# Where the registry sits inside a backup archive (category `records`).
REGISTRY_ARC_PREFIX = 'records/off-record'

_load_projects = None
_load_agent_log = None
_update_agent_log = None


def wire(*, load_projects_fn, load_agent_log_fn, update_agent_log_fn):
    global _load_projects, _load_agent_log, _update_agent_log
    _load_projects = load_projects_fn
    _load_agent_log = load_agent_log_fn
    _update_agent_log = update_agent_log_fn


def registry_path() -> Path:
    return _off_record.registry_path()


def is_registry_member(arcname) -> bool:
    """True for the archive member that holds the registry."""
    return str(arcname or '') == f'{REGISTRY_ARC_PREFIX}/{registry_path().name}'


def merge_archived_registry(raw: bytes, live_path=None) -> list:
    """A restore found the registry in the archive: union its marks into the
    live file. Returns the ids added. Raises ValueError for an archive member
    that is not a registry, OSError when the live file cannot be written."""
    marks = json.loads(raw.decode('utf-8'))
    if not isinstance(marks, dict):
        raise ValueError('archived off-the-record registry is not a mapping')
    return _incognito_registry.merge(Path(live_path) if live_path else registry_path(), marks)


def _projects() -> list:
    if _load_projects is None:
        return []
    return [p for p in (_load_projects() or []) if isinstance(p, dict) and p.get('id')]


def rebuild_marks() -> dict:
    """Put back every mark a row or a tombstone still vouches for.
    -> {'projects': n, 'marked': n, 'unreadable': bool}. Never raises."""
    out = {'projects': 0, 'marked': 0, 'unreadable': False}
    try:
        projects = _projects()
    except Exception as e:
        _log(f'[off-record] repair: projects unreadable: {e}')
        return out
    for project in projects:
        pid = project['id']
        ids = []
        try:
            rows = _load_agent_log(pid) if _load_agent_log is not None else []
            ids = _off_record.marked_row_ids(rows)
        except Exception as e:
            _log(f'[off-record] repair: agent log of {pid} unreadable: {e}')
        try:
            for i in _forget.tombstone_ids(pid):
                if i not in ids:
                    ids.append(i)
        except Exception as e:
            _log(f'[off-record] repair: forget records of {pid} unreadable: {e}')
        out['projects'] += 1
        if not ids:
            continue
        registry = _off_record.snapshot()
        if registry is None:
            # Unreadable: every gate already answers "off the record". The
            # marks are queued and written when the file reads again.
            out['unreadable'] = True
            _off_record.mark(ids)
            continue
        missing = [i for i in ids if i not in registry]
        if missing:
            _off_record.mark(missing)
            out['marked'] += len(missing)
    if out['marked']:
        _log(f"[off-record] repair: put back {out['marked']} mark(s) "
             f"from agent-log rows and forget records")
    return out


def reapply_tombstones() -> dict:
    """Run every forget that was not undone again (see
    `conversation_forget.reapply`). -> {'tombstones': n, 'changed': n,
    'failed': [forget ids]}. Never raises."""
    out = {'tombstones': 0, 'changed': 0, 'failed': []}
    try:
        projects = _projects()
    except Exception as e:
        _log(f'[off-record] repair: projects unreadable: {e}')
        return out
    for project in projects:
        pid = project['id']
        try:
            forget_ids = _forget.active_manifests(pid)
        except Exception as e:
            _log(f'[off-record] repair: forget records of {pid} unreadable: {e}')
            continue
        for forget_id in forget_ids:
            out['tombstones'] += 1
            try:
                rows = _load_agent_log(pid) if _load_agent_log is not None else []
                done = _forget.reapply(project, forget_id, rows=rows,
                                       update_agent_log=_update_agent_log)
            except Exception as e:
                out['failed'].append(forget_id)
                _log(f'[off-record] repair: forget {pid}/{forget_id} not re-applied: {e}')
                continue
            if any(v for k, v in done.items() if k not in ('forget_id', 'skipped', 'legacy')):
                out['changed'] += 1
                _log(f'[off-record] repair: forget {pid}/{forget_id} re-applied: {done}')
    return out


def stamp_signal_ids() -> int:
    """-> the stored signals that gained an id. Never raises."""
    stamped = 0
    try:
        projects = _projects()
    except Exception as e:
        _log(f'[off-record] repair: projects unreadable: {e}')
        return stamped
    for project in projects:
        pid = project['id']
        try:
            rows = _load_agent_log(pid) if _load_agent_log is not None else []
            stamped += _signals.stamp_ids(pid, rows)
        except Exception as e:
            _log(f'[off-record] repair: Distiller signals of {pid} not stamped: {e}')
    return stamped


def after_restore(reason='') -> dict:
    """A backup restore, a project import or a rollback just finished."""
    marks = rebuild_marks()
    tombstones = reapply_tombstones()
    # After the tombstones: what a restore brought back of a forgotten chat
    # has just been moved out again, so only signals that stay are stamped.
    stamped = stamp_signal_ids()
    _log(f"[off-record] after {reason or 'restore'}: {marks['marked']} mark(s) put back, "
         f"{stamped} signal(s) given their transcript ids, "
         f"{tombstones['changed']} of {tombstones['tombstones']} forget(s) re-applied, "
         f"{len(tombstones['failed'])} failed")
    return {'marks': marks, 'signals_stamped': stamped, 'tombstones': tombstones}
