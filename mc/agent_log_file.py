"""Shared agent-log transactions for the server and offline repair tools."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator

from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc.delivery_attempt import DeliveryAttempt, pending_fields

_guard = threading.Lock()
_locks: dict[str, Any] = {}
_held = threading.local()


@contextmanager
def process_lock(path: Path) -> Iterator[None]:
    # Case aliases must share a lock even while the log has been moved out.
    # Serializing distinct case-only names on case-sensitive disks is harmless.
    key = str(path.parent.resolve() / path.name).casefold()
    with _guard:
        lock = _locks.setdefault(key, threading.RLock())
    with lock:
        yield


@contextmanager
def transaction(path: Path, *, create: bool = True) -> Iterator[None]:
    """ReviewStore's OS byte-lock pattern; no transcript/model I/O here.

    The .lock sidecar is not JSON, so project discovery never treats it as a
    project. Closing releases the OS lock, including after a process crash.
    """
    key = os.path.normcase(str(path.resolve()))
    with process_lock(path):
        held = getattr(_held, 'paths', set())
        sidecar = path.with_suffix('.lock')
        # Deletion may refuse and must not leave a new file behind. With no
        # sidecar the process lock still excludes the server's readers.
        if key in held or (not create and not sidecar.exists()):
            yield
            return
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
        with sidecar.open('a+b' if create else 'r+b') as stream:
            if create and stream.tell() == 0:
                stream.write(b'0')
                stream.flush()
            deadline = time.monotonic() + 10
            while True:
                try:
                    stream.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
            _held.paths = held | {key}
            try:
                yield
            finally:
                _held.paths = held


def claim_rows(rows: list[dict]) -> list[dict]:
    for row in rows:
        if not row.get('delivery_attempt_id'):
            row.update(pending_fields({}))
    return deepcopy(rows)


def all_rows_claimed(rows: Any) -> bool:
    """True when every row is a dict that already carries an attempt id."""
    return isinstance(rows, list) and all(
        isinstance(r, dict) and r.get('delivery_attempt_id') for r in rows)


def known_transcript_ids(rows: Any) -> set[str]:
    """Every Claude transcript id the log already knows (MC-1179 S1).

    A row's `claude_session_id` is its CURRENT transcript; `claude_session_ids`
    lists every transcript the conversation has used (one more per context
    rollover or fresh-session resume). Reading only the first made each earlier
    transcript look unknown, so the backfill re-imported it as a fake
    "interrupted" row.
    """
    known: set[str] = set()
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        if r.get('claude_session_id'):
            known.add(r['claude_session_id'])
        ids = r.get('claude_session_ids')
        if isinstance(ids, list):
            known.update(c for c in ids if c and isinstance(c, str))
    return known


def merge_rows(rows: list[dict], before: list[dict], after: list[dict]) -> int:
    original = {r['delivery_attempt_id']: r for r in before}
    inserted_any = False
    applied = 0
    for changed in after:
        token = changed.get('delivery_attempt_id')
        prior = original.get(token)
        if prior is None:
            csid = changed.get('claude_session_id')
            if (csid and changed.get('synthesized') and not changed.get('session_id')
                    and csid not in known_transcript_ids(rows)):
                inserted = deepcopy(changed)
                inserted.update(pending_fields({}))
                rows.insert(0, inserted)
                inserted_any = True
                applied += 1
            continue
        if prior == changed or not isinstance(token, str) or not token:
            continue
        current = next((r for r in rows if DeliveryAttempt(token).owns_row(r)), None)
        if current is not None and current == prior:
            current.update(deepcopy(changed))
            applied += 1
    if inserted_any:
        rows.sort(key=lambda r: r.get('ts', ''), reverse=True)
    return applied


def snapshot(path: Path) -> list[dict]:
    """Offline --apply claim, before potentially slow transcript reads."""
    with transaction(path):
        rows = json.loads(read_text_with_retry(path))
        needs_claim = not all_rows_claimed(rows)
        before = claim_rows(rows)
        if needs_claim:  # MC-1179 AP34: a read of a fully claimed log writes nothing
            write_json_atomic(path, rows, indent=2, ensure_ascii=False)
        return before


def commit(path: Path, before: list[dict], after: list[dict]) -> int:
    with transaction(path):
        rows = json.loads(read_text_with_retry(path))
        applied = merge_rows(rows, before, after)
        write_json_atomic(path, rows, indent=2, ensure_ascii=False)
        return applied
