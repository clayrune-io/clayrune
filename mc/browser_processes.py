"""Process inspection for browser-pane profile ownership."""
from __future__ import annotations

import os
import sys
from collections.abc import Sequence

from mc.browser_engine import executable_override

_BROWSER_IMAGES = {'chrome.exe', 'chrome', 'chromium', 'google chrome', 'google chrome for testing',
                   'google-chrome', 'google-chrome-stable'}


def scan() -> list[tuple[int, list[str]]] | None:
    """Read argument boundaries from the OS, including paths with spaces."""
    try:
        import psutil

        images = _BROWSER_IMAGES | {os.path.basename(executable_override() or '').casefold()}
        rows = []
        for process in psutil.process_iter(['name']):
            if (process.info.get('name') or '').casefold() in images:
                try:
                    rows.append((process.pid, process.cmdline()))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        return rows
    except Exception as e:
        print(f'[browser] chromium process scan failed: {e}', flush=True)
        return None


def switches(argv: Sequence[str]) -> dict[str, str] | None:
    """Collect browser switches up to the end-of-options marker.

    Refuse repeated ownership or debugging flags instead of guessing which
    value the browser used.
    """
    found: dict[str, str] = {}
    for arg in argv[1:]:
        if arg == '--':
            break
        if arg.startswith('--'):
            name = arg[2:]
        elif arg.startswith('-') or (sys.platform == 'win32' and arg.startswith('/')):
            name = arg[1:]
        else:
            continue
        key, _, value = name.partition('=')
        key = '--' + (key.lower() if sys.platform == 'win32' else key)
        if key in ('--user-data-dir', '--remote-debugging-port') and key in found:
            return None
        found[key] = value
    return found


def owns_debug_port(pid: int, port: int) -> bool:
    """Only send Browser.close to the listener belonging to the pane PID."""
    try:
        import psutil
    except ImportError as e:
        print(f'[browser] could not inspect debugging port ownership: {e}', flush=True)
        return False

    try:
        process = psutil.Process(pid)
        connections = process.net_connections if hasattr(process, 'net_connections') else process.connections
        # _cdp_browser_close connects to this exact IPv4 loopback endpoint.
        return any(conn.status == psutil.CONN_LISTEN and conn.laddr == ('127.0.0.1', port)
                   for conn in connections(kind='tcp'))
    except (psutil.Error, OSError) as e:
        print(f'[browser] could not confirm debugging port ownership for PID {pid}: {e}', flush=True)
        return False


def still_matches(pid: int, argv: list[str]) -> bool:
    """Recheck the candidate at kill time in case the PID has been recycled."""
    try:
        import psutil
    except ImportError as e:
        print(f'[browser] could not confirm pane process identity: {e}', flush=True)
        return False

    try:
        return psutil.Process(pid).cmdline() == argv
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError) as e:
        print(f'[browser] could not confirm pane process identity for PID {pid}: {e}', flush=True)
        return False
