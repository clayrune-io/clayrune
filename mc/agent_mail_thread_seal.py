"""Keep a pull thread's seal equal to the continuation snapshot it covers.

`mail_pull_threads.continuation_digest` is the SHA-256 of the thread's
`mail_continuations.snapshot`, and the pull receiver refuses custody of a reply
(`unknown_thread`) when they differ. The rollover rebind rewrote the snapshot's
`native_id` and left the digest alone, so every reply to a chat that had rolled
was refused and held at the relay, silently (found 2027-01-01, 90 of 121 live
threads).

* `reseal` - same transaction as a rebind: moves the digest with the snapshot,
  only if the digest provably covered this snapshot before the change.
* `heal`   - repairs threads broken before that existed.

The proof, in both: the stored digest must be reproduced by the same snapshot
carrying a native id this machine has really run. A digest that differs for any
other reason (project, session, permissions, question) matches no candidate and
the thread stays refused. The receiver's check is not loosened.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable

from mc.core import _log

_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')


def encode(snapshot: dict[str, Any]) -> str:
    """The one snapshot encoding (MailWake.bind), which the digest is taken over."""
    return json.dumps(snapshot, sort_keys=True, separators=(',', ':'))


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def proves(raw: str, sealed: str, natives: Iterable[str]) -> str:
    """The native id under which snapshot `raw` hashes to `sealed`, or ''."""
    snap = json.loads(raw)
    own = snap.get('native_id')
    if digest(raw) == sealed:
        return own or ''
    marker = '@native@'
    head, found, tail = encode({**snap, 'native_id': marker}).partition(f'"native_id":"{marker}"')
    if not found:
        return ''
    # Hash the shared head once: candidates can be every transcript on the machine.
    base, rest = hashlib.sha256((head + '"native_id":"').encode('utf-8')), ('"' + tail).encode('utf-8')
    for native_id in natives:
        if not _ID.match(native_id):
            continue
        trial = base.copy()
        trial.update(native_id.encode('ascii') + rest)
        if trial.hexdigest() == sealed:
            return native_id
    return ''


def _has_pull(db: Any) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_pull_threads'"
                      ).fetchone() is not None


def reseal(db: Any, thread_hash: str, before: str, after: str, natives: Iterable[str]) -> bool:
    """Inside the caller's transaction: the snapshot went `before` -> `after`.

    False when there is no pull thread, or its digest never covered `before`.
    """
    if not _has_pull(db):
        return False
    row = db.execute('SELECT continuation_digest FROM mail_pull_threads WHERE thread_hash=?',
                     (thread_hash,)).fetchone()
    if row is None or not proves(before, row[0], natives):
        return False
    return db.execute('UPDATE mail_pull_threads SET continuation_digest=? WHERE thread_hash=? '
                      'AND continuation_digest=?', (digest(after), thread_hash, row[0])).rowcount == 1


def transcript_ids(root: Path | None = None) -> set[str]:
    """Native ids of every Claude conversation that has run on this machine."""
    root = root or Path.home() / '.claude' / 'projects'
    return {path.stem for path in root.glob('*/*.jsonl')}


def heal(store: Any, natives: Iterable[str] | None = None) -> dict[str, int]:
    """Reseal active threads an earlier rebind left behind. Idempotent.

    Hashing runs outside the write transaction; each update re-checks that
    neither the snapshot nor the digest moved meanwhile.
    """
    with store._read() as db:
        if not _has_pull(db):
            return {'healed': 0, 'unproven': 0}
        rows = [tuple(r) for r in db.execute(
            'SELECT p.thread_hash,p.continuation_digest,c.snapshot FROM mail_pull_threads p '
            'JOIN mail_continuations c USING(thread_hash) JOIN thread_bindings b USING(thread_hash) '
            "WHERE p.state='active' AND b.revoked_at IS NULL")]
    stale = [r for r in rows if digest(r[2]) != r[1]]
    if not stale:
        return {'healed': 0, 'unproven': 0}
    known = set(transcript_ids() if natives is None else natives)
    proven, recent = [], []          # one chat's threads usually share an id: try those first
    for thread_hash, sealed, raw in stale:
        found = proves(raw, sealed, recent) or proves(raw, sealed, known)
        if found:
            proven.append((digest(raw), thread_hash, sealed, raw))
            if found not in recent:
                recent.append(found)
    healed = 0
    if proven:
        with store._tx() as db:
            for new, thread_hash, sealed, raw in proven:
                healed += db.execute(
                    'UPDATE mail_pull_threads SET continuation_digest=? WHERE thread_hash=? '
                    'AND continuation_digest=? AND EXISTS(SELECT 1 FROM mail_continuations c '
                    'WHERE c.thread_hash=mail_pull_threads.thread_hash AND c.snapshot=?)',
                    (new, thread_hash, sealed, raw)).rowcount
    unproven = len(stale) - len(proven)
    _log(f'[agent-mail] thread seal: {healed} thread(s) repaired, {unproven} left refused', flush=True)
    return {'healed': healed, 'unproven': unproven}


class HealOnce:
    """One heal per server process, retried on a later pass if the store was not ready."""

    def __init__(self) -> None:
        self.done = False

    def __call__(self, store: Any) -> None:
        if not self.done:
            heal(store)
            self.done = True
