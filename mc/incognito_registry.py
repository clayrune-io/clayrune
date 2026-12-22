"""Durable transcript privacy marks with an in-process retry on read recovery."""

import atexit
import json
import threading
from pathlib import Path

from mc.core import _atomic_write_text, _log, now_iso


_lock = threading.RLock()
_pending: dict[Path, dict[str, str]] = {}
# What this process last read from or wrote to each registry file. A file
# that held marks and is then removed under a running server is NOT a fresh
# install: `load` answers from here and writes the file back, so no transcript
# reader sees "nothing is off the record" between the loss and the next start
# (which rebuilds from rows and forget records, mc/off_record_repair.py).
# Emptied only by `unmark`; a new process starts without it.
_last_good: dict[Path, dict[str, str]] = {}
# Called with the ids after a mark lands, outside `_lock`: a store holding
# transcript text on disk drops them there (mc/session_row_store.py).
_listeners: list = []


def on_marked(listener) -> None:
    _listeners.append(listener)


def _tell(session_ids) -> None:
    for listener in _listeners:
        try:
            listener(session_ids)
        except Exception as e:
            _log(f'[incognito] a mark listener failed: {e}')


def load(path: Path) -> dict[str, str] | None:
    """Read the registry and retry pending marks before returning a snapshot.

    An unreadable file stays in place and returns None so callers fail closed.
    A failed write still returns a snapshot that includes the pending marks.
    """
    with _lock:
        lost = False
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            data = dict(_last_good.get(path) or {})
            lost = bool(data)
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(data, dict):
            return None

        pending = _pending.get(path)
        missing = {}
        if pending:
            missing = {sid: stamp for sid, stamp in pending.items() if sid not in data}
            data.update(missing)
        if missing or lost:
            if lost:
                _log(f'[incognito] the registry file was removed while running; '
                     f'writing its {len(data)} mark(s) back', level='error')
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
            except (OSError, ValueError, RecursionError) as exc:
                _log(f'[incognito] failed to persist pending transcript marks: {exc}')
                return data
        if pending:
            del _pending[path]
        _last_good[path] = dict(data)
        return data


def mark(path: Path, session_id: str) -> None:
    with _lock:
        # A live incognito chat re-marks itself every turn: only a new mark is news.
        known = session_id in _last_good.get(path, {})
        _pending.setdefault(path, {}).setdefault(session_id, now_iso())
        if load(path) is None:
            _log('[incognito] incognito registry is unreadable; leaving it in place')
    if not known:
        _tell([session_id])


def unmark(path: Path, session_ids) -> list[str]:
    """Remove marks ("Keep on the record", "Undo forget"). Returns the ids
    that were actually removed.

    Raises OSError when the registry cannot be read or written: an unmark
    that silently did nothing would leave the conversation off the record
    while the caller reports it restored. An unreadable file is left in
    place, as `load` leaves it. Pending marks for these ids are dropped too,
    otherwise the next `load` would write them straight back.
    """
    wanted = {sid for sid in session_ids if sid}
    with _lock:
        data = load(path)
        if data is None:
            raise OSError('incognito registry is unreadable')
        pending = _pending.get(path)
        if pending:
            for sid in wanted:
                pending.pop(sid, None)
            if not pending:
                del _pending[path]
        removed = sorted(sid for sid in wanted if sid in data)
        if removed:
            for sid in removed:
                del data[sid]
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
            _last_good[path] = dict(data)
        return removed


def merge(path: Path, marks) -> list[str]:
    """Union `marks` ({id: marked_at}) into the registry; returns the ids
    added. A restore uses this instead of copying the archived file over the
    live one: the registry never shrinks except through `unmark`, so a
    backup taken before a Forget cannot put that conversation back on the
    record. Existing stamps are kept.

    Raises OSError when the live registry cannot be read or written (the
    caller must not report the marks as carried over when they were not).
    """
    wanted = {sid: (stamp if isinstance(stamp, str) and stamp else now_iso())
              for sid, stamp in (marks.items() if isinstance(marks, dict) else ())
              if isinstance(sid, str) and sid}
    with _lock:
        data = load(path)
        if data is None:
            raise OSError('incognito registry is unreadable')
        added = sorted(sid for sid in wanted if sid not in data)
        if added:
            for sid in added:
                data[sid] = wanted[sid]
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
            _last_good[path] = dict(data)
    if added:
        _tell(added)
    return added


@atexit.register
def report_unpersisted_marks() -> None:
    with _lock:
        session_ids = {sid for pending in _pending.values() for sid in pending}
    for sid in sorted(session_ids):
        _log(f'[incognito] pending transcript mark at shutdown: {sid}', level='error')
