"""The pids above a process, reading the process table once.

On Windows ``psutil.Process.parents()`` lists every process on the machine
again for each ancestor, and holds the interpreter lock while it does (about
12 ms a level with 450 processes). The caller check runs that several times for
each test-progress report, so a full test run kept the whole server waiting:
/api/floor took 6 to 40 seconds (MC-1225).

This walk takes one listing and applies psutil's own rule to every step: a
parent that started after its child is a reused pid, and the chain ends there.
Start times are read live, never from the listing. Elsewhere psutil reads one
small file per level, so its own walk is used unchanged.
"""
from __future__ import annotations

from typing import Any


def _windows_table(psutil: Any) -> dict[int, int] | None:
    """{pid: parent pid}, or None when psutil has no such listing (another
    system, a test double, a future psutil)."""
    fn: Any = getattr(getattr(psutil, '_pswindows', None), 'ppid_map', None)
    return fn() if callable(fn) else None


def parent_pids(psutil: Any, proc: Any) -> list[int]:
    """The pids of ``proc.parents()``, nearest first. Raises what that raises:
    a caller must not read a failed walk as "no parents"."""
    table = _windows_table(psutil)
    if table is None:
        return [int(p.pid) for p in proc.parents()]
    pid = int(proc.pid)
    if pid not in table:
        raise psutil.NoSuchProcess(pid)
    chain: list[int] = []
    created = psutil.Process(pid).create_time()
    while pid:  # pid 0 is the root of the Windows process table
        above = table.get(pid)
        if above is None or above == pid or above in chain:
            break
        try:
            above_created = psutil.Process(above).create_time()
        except psutil.NoSuchProcess:
            break
        if above_created > created:
            break
        chain.append(above)
        pid, created = above, above_created
    return chain
