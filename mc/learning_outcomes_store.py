"""Append and read the per-session outcome records (learning plan step 2).

Files, all under ``<data root>/data/learning/`` and OUTSIDE ``data/projects/``
(every .json there is read as a project):

  outcomes/<project_id>.jsonl      'session' and 'followup' lines, append-only
  human_sends/<project_id>.jsonl   one line per message a person sent, no text
  state.json                       when person-send counting started

Readers take the newest line per session. The one removal is Forget
(mc/conversation_forget.py): `forget` moves a conversation's lines into the
forget archive and `unforget` puts them back when the forget is undone.

Stdlib only apart from the data root, so the report tool can import it.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Callable, Optional

import mc.project_sync as _sync
from mc.core import _atomic_write_text, _log

SESSION = 'session'
FOLLOWUP = 'followup'
_SAFE = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
_ARCHIVE_DIR = 'learning_outcomes'

# Tests and the report tool point this somewhere explicit; None = the server's
# data root (project_sync, wired at startup).
ROOT: Optional[Path] = None
_lock = threading.RLock()


def root() -> Optional[Path]:
    if ROOT is not None:
        return Path(ROOT)
    base = getattr(_sync, '_data_root', None)
    return None if base is None else Path(base) / 'data' / 'learning'


def _path(folder: str, project_id: str) -> Optional[Path]:
    base = root()
    if base is None or not _SAFE.match(project_id or ''):
        return None
    return base / folder / f'{project_id}.jsonl'


def outcomes_path(project_id: str) -> Optional[Path]:
    return _path('outcomes', project_id)


def sends_path(project_id: str) -> Optional[Path]:
    return _path('human_sends', project_id)


def projects() -> list:
    """Project ids that have an outcome file."""
    base = root()
    if base is None or not (base / 'outcomes').is_dir():
        return []
    return sorted(p.stem for p in (base / 'outcomes').glob('*.jsonl'))


def _lines(path: Optional[Path]) -> list:
    """Parsed lines. A damaged line is skipped and logged, never fatal."""
    if path is None or not path.is_file():
        return []
    out, bad = [], 0
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            bad += 1
            continue
        if isinstance(row, dict):
            out.append(row)
    if bad:
        _log(f'[learning] {path.name}: {bad} unreadable line(s) skipped')
    return out


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    with open(path, 'a+b') as fh:
        # A crash can leave a half line with no newline; do not glue onto it.
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b'\n':
                data = b'\n' + data
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def append(project_id: str, row: dict, *, allowed: Optional[Callable[[], bool]] = None) -> bool:
    """Append one line. `allowed` is asked under the store lock, so a Forget
    that lands while a record is being built cannot be followed by it."""
    path = outcomes_path(project_id)
    if path is None:
        return False
    with _lock:
        if allowed is not None and not allowed():
            return False
        _append(path, row)
    return True


def read(project_id: str) -> list:
    """Every line, oldest first."""
    return _lines(outcomes_path(project_id))


def latest(project_id: str) -> dict:
    """{session_id: (newest session line, newest followup after it or None)}."""
    out: dict = {}
    for row in read(project_id):
        sid = row.get('session_id')
        if not sid:
            continue
        if row.get('type') == SESSION:
            out[sid] = (row, None)
        elif row.get('type') == FOLLOWUP and sid in out:
            out[sid] = (out[sid][0], row)
    return out


# ── person sends ────────────────────────────────────────────────────────────

def _state_path() -> Optional[Path]:
    base = root()
    return None if base is None else base / 'state.json'


def since() -> str:
    """ISO time person-send counting has run since without a break, or ''."""
    path = _state_path()
    try:
        return str(json.loads(path.read_text(encoding='utf-8')).get('since') or '') if path else ''
    except (OSError, ValueError, AttributeError):
        return ''


def start_counting(now: str) -> str:
    """Stamp the switch-on time if there is none. Returns the stamp in force."""
    with _lock:
        have = since()
        path = _state_path()
        if have or path is None:
            return have
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(path, json.dumps({'since': now}))
        return now


def stop_counting() -> None:
    """The flag is off: sends go uncounted from here, so the next switch-on
    must get a new stamp."""
    path = _state_path()
    with _lock:
        if path is not None and path.is_file():
            path.unlink()


def record_human_send(project_id: str, session_id: str, at: str) -> None:
    path = sends_path(project_id)
    if path is None or not session_id:
        return
    with _lock:
        start_counting(at)
        _append(path, {'session_id': session_id, 'at': at})


def human_sends(project_id: str, ids) -> int:
    wanted = set(ids)
    return sum(1 for r in _lines(sends_path(project_id)) if r.get('session_id') in wanted)


# ── forget ──────────────────────────────────────────────────────────────────

def _names(row: dict, ids: set) -> bool:
    if row.get('session_id') in ids:
        return True
    return bool(ids.intersection(row.get('ids') or ()))


def forget(project_id: str, ids, dest: Path) -> int:
    """Move every line about these ids out of both files into `dest`.
    Returns the count. Raises OSError if a file cannot be rewritten."""
    wanted = {i for i in ids if i}
    moved = 0
    with _lock:
        for folder, path in (('outcomes', outcomes_path(project_id)),
                             ('human_sends', sends_path(project_id))):
            if path is None or not path.is_file():
                continue
            kept, gone = [], []
            for raw in path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True):
                try:
                    row = json.loads(raw)
                except ValueError:
                    row = None
                hit = isinstance(row, dict) and _names(row, wanted)
                # A damaged line that still names the id goes too.
                hit = hit or (row is None and any(i in raw for i in wanted))
                (gone if hit else kept).append(raw)
            if not gone:
                continue
            archive = dest / _ARCHIVE_DIR / f'{folder}.jsonl'
            archive.parent.mkdir(parents=True, exist_ok=True)
            with open(archive, 'a', encoding='utf-8', newline='') as fh:
                fh.writelines(gone)
            _atomic_write_text(path, ''.join(kept))
            moved += len(gone)
    return moved


def unforget(project_id: str, dest: Path) -> int:
    """Undo of a forget: put the archived lines back."""
    back = 0
    with _lock:
        for folder, path in (('outcomes', outcomes_path(project_id)),
                             ('human_sends', sends_path(project_id))):
            archive = dest / _ARCHIVE_DIR / f'{folder}.jsonl'
            if path is None or not archive.is_file():
                continue
            rows = _lines(archive)
            for row in rows:
                _append(path, row)
            back += len(rows)
            archive.replace(archive.with_suffix('.restored'))
    return back
