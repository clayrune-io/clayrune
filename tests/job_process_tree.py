"""End a test's job shell together with everything it started.

``proc.kill()`` ends only the shell. Git bash creates each program suspended and
resumes it afterwards; a shell killed between the two leaves a python.exe that
never runs and never exits (MC-1299: five of them on one box, the oldest a day
old). A shell killed later leaves the program running.

The tree is frozen from the top before anything is killed, so no process can
start another one while the list is being read. Windows answers "access denied"
for a process that is already exiting, so a refusal is not an error by itself:
what counts is that nothing is alive at the end.
"""
from __future__ import annotations

import psutil

_GOING = (psutil.NoSuchProcess, psutil.AccessDenied)


def kill_tree(proc) -> None:
    """Kill ``proc`` (a live Popen) and every descendant; fail if one survives."""
    if proc.poll() is not None:
        return
    frozen: dict[int, psutil.Process] = {}
    try:
        root = psutil.Process(proc.pid)
        found = [root]
        while found:
            for member in found:
                frozen[member.pid] = member
                try:
                    member.suspend()
                except _GOING:
                    pass
            found = [c for c in root.children(recursive=True) if c.pid not in frozen]
    except psutil.NoSuchProcess:
        pass
    for member in reversed(list(frozen.values())):
        try:
            member.kill()
        except _GOING:
            pass
    proc.wait(timeout=10)
    _gone, alive = psutil.wait_procs(list(frozen.values()), timeout=10)
    assert not alive, f'still running: {[p.pid for p in alive]}'
