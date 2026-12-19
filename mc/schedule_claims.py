"""One dispatch per (schedule, slot), and no slot lost to a dead claimant.

WHY CLAIMS EXIST (MC-909). The schedules store is an unlocked read-modify-write
on one JSON file. That is safe with one scheduler and silently wrong with two:
both read the same due `next_run`, both dispatch, and the last writer wins on the
roll-forward. MEASURED 2026-08-30: schedule 99f1ae73 fired once at 11:00:22Z and
produced two full [Position review] sweeps 112ms apart, which raced on the
position sidecar and cleared a flag that was waiting on a human (MC-910). The
second scheduler existed because the port guard let a second Clayrune boot beside
a live one (MC-908, fixed 2026-09-01). This is the defence under that fix.

`O_CREAT|O_EXCL` is the primitive: one atomic syscall on NTFS and POSIX, so no
lock file and no lease.

WHY CLAIMS ARE MARKED (MC-1284). A claim alone says "someone started on this
slot", not "the run happened". A server that died between the two left a claim
that read as taken forever, and the run was never made and never reported (seen
2026-11-19 after a forced restart). So a claim records who made it (pid AND
process start time, because a pid can be reused), and `settle` appends a
`dispatched` line once the run has started, or was deliberately skipped or failed
with a recorded error.

Reading an existing claim:

  dispatched                         -> not ours, skip
  not dispatched, claimant alive     -> not ours, skip
  not dispatched, claimant gone      -> take it over, and log it
  anything we cannot read or parse   -> not ours, skip (includes every claim
                                        written before MC-1284: never fire twice
                                        on upgrade)

Takeover is a new file, `<key>.1.claim` (then `.2`, ...), created with the same
`O_CREAT|O_EXCL`, so two live schedulers cannot both win it. The highest
generation is the claim in force.

WHAT WINDOW REMAINS.
  * Died after starting the run and before `settle` wrote the mark: the slot
    reads as not dispatched and is run AGAIN. Fails toward a duplicate.
  * Died between creating the claim file and writing its owner line: the file is
    unreadable, so it counts as dispatched and the run is NOT made. Fails toward
    a lost run.
  * Died after `settle` and before the scheduler saved the schedules file: not
    run again, and that fire's `last_run` / `last_error` may be missing.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from mc.agent_shim import proc_create_time, process_state
from mc.core import _log, now_iso

_VERSION = 2
_MARK = 'dispatched'
_MAX_GENERATIONS = 100

# Claims this process made and has not yet marked. Memory only on purpose: it
# must die with the process, because that is what makes a claim takeable.
_held: Dict[Tuple[str, str], Path] = {}
_held_lock = threading.Lock()


def _key(sched_id: str, slot: str) -> str:
    return hashlib.sha1(f'{sched_id}@{slot}'.encode()).hexdigest()[:16]


def _path(cdir: Path, key: str, generation: int) -> Path:
    return cdir / (f'{key}.{generation}.claim' if generation else f'{key}.claim')


def _create(path: Path, sched_id: str, slot: str) -> None:
    """Create the claim file. FileExistsError means someone else has it."""
    pid = os.getpid()
    owner = {'v': _VERSION, 'sched_id': sched_id, 'slot': slot, 'pid': pid,
             'start': proc_create_time(pid), 'at': now_iso()}
    line = json.dumps(owner) + '\n'
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        fh.write(line)


def _owner_if_open(path: Path) -> Optional[dict]:
    """The owner record of an UNMARKED claim, else None (marked, pre-MC-1284,
    half-written or unreadable: all count as dispatched)."""
    try:
        lines = path.read_text(encoding='utf-8').split('\n')
        owner = json.loads(lines[0])
        if owner.get('v') != _VERSION or not isinstance(owner.get('pid'), int):
            return None
        if any(line.startswith(_MARK) for line in lines[1:]):
            return None
        start = owner.get('start')
        if start is not None and not isinstance(start, (int, float)):
            return None
        return owner
    except (OSError, ValueError, AttributeError):
        return None


def claim(claims_dir: Callable[[], Path], sched_id: str, slot: str) -> bool:
    """True if THIS process may dispatch (sched_id, slot); False if not.

    A True answer must be followed by `settle`. Never raises.

    Fails OPEN: if the claim directory can't be written (read-only volume,
    permissions) we return True and dispatch. A missed run is a worse failure
    than the rare duplicate this guards against, and the duplicate needs two
    live instances to happen at all.
    """
    if not sched_id or not slot:
        return True
    # Preparing the directory is a SEPARATE try: mkdir(parents=True) raises
    # FileExistsError when a path component is a file, and that must fail open
    # rather than being mistaken for "another instance holds this slot".
    try:
        cdir = claims_dir()
        cdir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        _log(f'[scheduler] slot claim unavailable ({e}); dispatching anyway')
        return True
    try:
        key = _key(sched_id, slot)
        dead_pid = None
        for generation in range(_MAX_GENERATIONS):
            path = _path(cdir, key, generation)
            try:
                _create(path, sched_id, slot)
            except FileExistsError:
                owner = _owner_if_open(path)
                if owner and process_state(owner['pid'], owner.get('start')) == 'gone':
                    # Read again now it is known dead: it may have marked the
                    # claim and exited between the first read and that check.
                    if _owner_if_open(path):
                        dead_pid = owner['pid']
                        continue
                break
            with _held_lock:
                _held[(sched_id, slot)] = path
            if dead_pid is not None:
                _log(f'[scheduler] taking over {sched_id} @ {slot}: pid {dead_pid} claimed '
                     f'it and is gone without dispatching')
            return True
        _log(f'[scheduler] slot already claimed for {sched_id} @ {slot} - '
             f'skipping duplicate dispatch')
        return False
    except Exception as e:
        _log(f'[scheduler] slot claim unavailable ({e}); dispatching anyway')
        return True


def settle(sched_id: str, slot: str) -> None:
    """Mark a claim this process holds: the slot is dealt with and must not be
    run again. No-op if we hold no claim for it. Never raises."""
    with _held_lock:
        path = _held.pop((sched_id, slot), None)
    if path is None:
        return
    try:
        with open(path, 'a', encoding='utf-8') as fh:
            fh.write(f'{_MARK} at={now_iso()}\n')
    except OSError as e:
        _log(f'[scheduler] could not mark {sched_id} @ {slot} dispatched: {e} '
             f'(it may run again after a restart)')


def settle_held() -> None:
    """Mark every claim still held. The scheduler calls this when a pass ends by
    any route, so an unexpected error cannot leave a live process holding an
    unmarked claim."""
    with _held_lock:
        keys = list(_held)
    for sched_id, slot in keys:
        settle(sched_id, slot)


def prune(claims_dir: Callable[[], Path], keep_days: int = 7) -> None:
    """Drop claims older than keep_days. Best-effort; never raises.

    A slot's generations go together or not at all: removing `<key>.claim` while
    a newer takeover file remains would let the slot be claimed afresh."""
    try:
        cdir = claims_dir()
        if not cdir.exists():
            return
        cutoff = time.time() - keep_days * 86400
        slots: Dict[str, list] = {}
        for f in cdir.glob('*.claim'):
            slots.setdefault(f.name.split('.')[0], []).append(f)
        for files in slots.values():
            try:
                if all(f.stat().st_mtime < cutoff for f in files):
                    for f in files:
                        f.unlink()
            except OSError:
                pass
    except Exception as e:
        _log(f'[scheduler] claim prune failed: {e}')
