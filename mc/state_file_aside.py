"""A JSON state file that exists but does not parse is moved aside before a
fresh one is written (MC-1179 pass 03: ML27, S5.1, ML36).

Three small state files were each a read-modify-write whose reader answered
"empty" for a file it could not parse. The next write then saved an almost
empty store over the damaged one and whatever it held was gone:

  * the delivery telemetry sidecar (mc/memory_delivery.py),
  * the positions review sidecar (mc/positions_review.py),
  * a project's topic state file (mc/blueprints/topics_routes.py).

This is the same rule the skill stats sidecar got under ML8
(mc/skill_stats_file.py), written once for any JSON object file. That module
is not reused because its exception, its log lines and its "what was lost"
wording are about the Distiller's store.

Two different failures, kept apart because the right response differs:

* corrupt: the bytes were read and are not a JSON object (a torn or
  zero-filled write, a list, `null`, bad UTF-8). A WRITER moves the file to
  `<name>.corrupt-<UTC stamp>`, byte for byte, logs it, and starts fresh. The
  kept copy is for a human; nothing reads it back.
* unreadable: the read itself failed (a lock, a permission). The file may be
  perfectly good, so it is neither moved nor written over.

The kept copy's name does not end in `.json`, so a `*.json` glob over the
directory (the DATA_DIR rule in CLAUDE.md) cannot take it for anything.

Leaf module: standard library only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

Log = Optional[Callable[[str], object]]


class StateFileUnreadable(Exception):
    """The file exists and its contents could not be used."""

    def __init__(self, path: Path, reason: str, *, corrupt: bool):
        super().__init__(f'{path.name}: {reason}')
        self.path = path
        self.reason = reason
        self.corrupt = corrupt


def load(path) -> Optional[dict]:
    """The parsed object, or None when there is no file. An empty file reads
    as `{}`. Raises StateFileUnreadable for anything else; moves nothing."""
    path = Path(path)
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as e:
        raise StateFileUnreadable(path, f'not UTF-8 ({e.reason})', corrupt=True) from e
    except OSError as e:
        raise StateFileUnreadable(
            path, f'read failed ({e.__class__.__name__}: {e.strerror or e})',
            corrupt=False) from e
    try:
        data = json.loads(raw or '{}')
    except ValueError as e:
        raise StateFileUnreadable(path, f'not JSON ({e})', corrupt=True) from e
    if not isinstance(data, dict):
        raise StateFileUnreadable(
            path, f'JSON {type(data).__name__}, not an object', corrupt=True)
    return data


def move_aside(path, *, log: Log = None, what: str = 'state file',
               reason: str = '') -> Path:
    """Move a corrupt file aside, byte for byte, and return where it went.

    Never replaces an earlier kept copy. Raises OSError if the move fails; the
    caller must then NOT write, or the only copy of the old bytes is lost.
    """
    path = Path(path)
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    target = path.with_name(f'{path.name}.corrupt-{stamp}')
    n = 1
    while target.exists():
        n += 1
        target = path.with_name(f'{path.name}.corrupt-{stamp}-{n}')
    os.rename(path, target)
    if log:
        log(f"{what} corrupt{f' ({reason})' if reason else ''}: kept "
            f"{path.name} as {target.name} and started a fresh one. What the "
            f"old file held is in the kept copy, not in the new one.")
    return target


def load_for_update(path, *, log: Log = None, what: str = 'state file') -> dict:
    """For a read-modify-write caller that holds the file's lock.

    Returns the parsed object, or `{}` when there is no file or when a corrupt
    one has just been moved aside (logged). Raises StateFileUnreadable when
    the file could not be read or could not be moved: the caller's write must
    then not happen.
    """
    path = Path(path)
    try:
        data = load(path)
    except StateFileUnreadable as err:
        if not err.corrupt:
            if log:
                log(f"{what} unreadable, left in place and not written over: "
                    f"{path.name}: {err.reason}")
            raise
        try:
            move_aside(path, log=log, what=what, reason=err.reason)
        except OSError as move_err:
            if log:
                log(f"{what} corrupt and could not be moved aside, not written "
                    f"over: {path.name}: {err.reason}; {move_err}")
            raise StateFileUnreadable(
                path, f'{err.reason}; could not be moved aside ({move_err})',
                corrupt=False) from move_err
        return {}
    return {} if data is None else data
