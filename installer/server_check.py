"""Is a Clayrune server running on this port, and does it answer? (Windows)

    python installer/server_check.py 5199

start.bat asks this before it starts anything. The exit code is the answer:

    10  a server is running: open the window
    11  nothing holds the port (any more): start a server
    12  leave everything as it is

A TCP connect cannot tell. A server that hangs still takes connections for a
while, and later it refuses them although it still holds the port and the log
file (2026-12-21). So the port's holder is looked up, and asked over HTTP.

A process is ended only when a person clicked Yes, only when it is server.py of
this folder, and only when it still does not answer after the click.
"""
from __future__ import annotations

import http.client
import os
import sys
import time
from pathlib import Path

UP, START, LEAVE = 10, 11, 12
ROOT = Path(__file__).resolve().parent.parent
ANSWER_S = 10.0
TRIES = 2
# A server listens before it has finished starting, and answers only after that.
STARTUP_S = 120.0

RESTART = 'Clayrune is running but does not answer. Restart it?'
STRANGER = ('Clayrune cannot start: {name} (process {pid}) holds port {port} and does not answer. '
            'It was not recognised as this Clayrune, so nothing was ended. '
            'End it in the Task Manager, then open Clayrune again.')
STUCK = 'Clayrune could not be ended (process {pid}). End it in the Task Manager, then open Clayrune again.'

# What to ask for each address a server can listen on, IPv4 first.
_ASK_AT = {'0.0.0.0': '127.0.0.1', '127.0.0.1': '127.0.0.1', '::': '::1', '::1': '::1'}


def holder(port: int):
    """(address to ask, process id) of the listener on `port`, or None."""
    import psutil
    rows = {c.laddr.ip: c.pid for c in psutil.net_connections(kind='tcp')
            if c.status == psutil.CONN_LISTEN and c.laddr.port == port}
    return next(((ask, rows[ip]) for ip, ask in _ASK_AT.items() if ip in rows), None)


def answers(address: str, port: int, tries: int = TRIES) -> bool:
    """True for any HTTP answer, also a refusal: whoever refuses is not stuck."""
    for _ in range(tries):
        conn = http.client.HTTPConnection(address, port, timeout=ANSWER_S)
        try:
            conn.request('GET', '/api/version')
            conn.getresponse()
            return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
    return False


def is_our_server(proc) -> bool:
    """Does this process run server.py of this folder?"""
    import psutil
    try:
        python, *args = proc.cmdline()
    except (psutil.Error, OSError, ValueError):
        return False
    try:
        cwd = proc.cwd()
    except (psutil.Error, OSError):
        # Windows keeps the folder from a shortcut when the server runs at a
        # higher level, as the one of `clayrune-autostart.ps1 -AtBoot` does.
        # That one is started with the full path of this folder's own python.
        cwd = ROOT
        if not os.path.normcase(python).startswith(os.path.normcase(ROOT / '.venv') + os.sep):
            args = [a for a in args if os.path.isabs(a)]
    ours = os.path.normcase(ROOT / 'server.py')
    return any(os.path.normcase(os.path.realpath(os.path.join(cwd, a))) == ours
               for a in args if a.lower().endswith('server.py'))


def _box(text: str, buttons: int) -> int:
    import ctypes
    # Warning icon, "No" as the default button, in front of the other windows.
    return ctypes.windll.user32.MessageBoxW(None, text, 'Clayrune', buttons | 0x30 | 0x100 | 0x1000 | 0x10000)


def person_says_yes(text: str) -> bool:
    return _box(text, 4) == 6


def tell(text: str) -> None:
    _box(text, 0)


def end(proc) -> bool:
    """End this one process. True when it is gone and has let go of the log."""
    import psutil
    try:
        # The venv's python.exe and start.bat's cmd.exe wait for the server with
        # the log open. They leave by themselves right after it.
        waiting = [p for p in proc.parents()[:2] if p.name().lower() in ('python.exe', 'pythonw.exe', 'cmd.exe')]
    except psutil.Error:
        waiting = []
    try:
        proc.kill()
    except psutil.NoSuchProcess:
        pass
    except psutil.Error:
        return False
    if not _gone([proc], 10):
        return False
    _gone(waiting, 3)
    return True


def _gone(procs, seconds: float) -> bool:
    """Looks instead of waiting on the process: Windows lets the shortcut end a
    server that runs at a higher level, but not wait on it (psutil's wait())."""
    until = time.monotonic() + seconds
    while any(p.is_running() for p in procs):
        if time.monotonic() > until:
            return False
        time.sleep(0.1)
    return True


def check(port: int) -> int:
    import psutil
    while True:
        found = holder(port)
        if found is None:
            return START
        address, pid = found
        if answers(address, port):
            return UP
        try:
            proc = psutil.Process(pid)
            name, age = proc.name(), time.time() - proc.create_time()
        except psutil.NoSuchProcess:
            continue
        except psutil.Error:
            tell(STRANGER.format(port=port, name='a program', pid=pid))
            return LEAVE
        if not is_our_server(proc):
            tell(STRANGER.format(port=port, name=name, pid=pid))
            return LEAVE
        if age < STARTUP_S:
            time.sleep(1)
            continue
        if not person_says_yes(RESTART):
            return LEAVE
        # The box may have been open for long: look again before ending anything.
        if holder(port) != found or not proc.is_running():
            continue
        if answers(address, port, tries=1):
            return UP
        if end(proc):
            return START
        tell(STUCK.format(pid=pid))
        return LEAVE


if __name__ == '__main__':
    sys.exit(check(int(sys.argv[1])))
