"""Is the running server older than the code in its own checkout?

Python is loaded once. A commit that lands after boot (a merge, a pull) is on
disk but not running until a restart, and nothing about the dashboard changes,
so people and agents report it as live. ``capture()`` records the commit at
boot; ``status()`` compares it with HEAD now.

Only server-side files count: ``static/`` is served from disk, so a
static-only commit needs no restart and must not raise this. Read-only: two
``git`` queries, no fetch, no writes. Silent on an install without ``.git``.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from mc.core import _log

# What the server process imports. Everything else (static/, docs/, tests/,
# tools/, installer/) is read from disk when used or never used by the server.
SERVER_PATHS = (':(top,glob)*.py', ':(top)mc', ':(top)mc_remote',
                ':(top)mc_remote_iface', ':(top)mc_tty_shim', ':(top)steward',
                ':(top)requirements.txt')

_CACHE_S = 30

_lock = threading.Lock()
_app_dir: Path | None = None
_git = None              # callable(args, cwd, timeout) -> (rc, output)
_load_project = None
_started_commit = ''
_cache: dict = {}
_cached_at = 0.0


def capture(app_dir, *, git, load_project=None) -> None:
    """Record the commit this process started on. Call once, at boot."""
    global _app_dir, _git, _load_project, _started_commit, _cache, _cached_at
    with _lock:
        _app_dir = Path(app_dir)
        _git = git
        _load_project = load_project
        _cache, _cached_at = {}, 0.0
        _started_commit = ''
        if not (_app_dir / '.git').exists():
            return
        try:
            rc, out = git(['rev-parse', 'HEAD'], _app_dir, 10)
        except Exception as e:
            _log(f'[stale-code] could not read the boot commit: {e}')
            return
        if rc == 0:
            _started_commit = out.strip()
        else:
            _log(f'[stale-code] could not read the boot commit: {out}')


def _check() -> dict:
    """Compare boot commit with HEAD. Raises on git failure."""
    rc, head = _git(['rev-parse', 'HEAD'], _app_dir, 10)  # type: ignore[misc]
    if rc != 0:
        raise RuntimeError(head)
    head = head.strip()
    out = {'stale': False, 'started_commit': _started_commit[:8],
           'head_commit': head[:8]}
    if head == _started_commit:
        return out
    rc, names = _git(['diff', '--name-only', _started_commit, head, '--',  # type: ignore[misc]
                      *SERVER_PATHS], _app_dir, 20)
    if rc != 0:
        raise RuntimeError(names)
    files = [f for f in names.splitlines() if f.strip()]
    if not files:
        return out
    rc, count = _git(['rev-list', '--count', f'{_started_commit}..{head}', '--',  # type: ignore[misc]
                      *SERVER_PATHS], _app_dir, 20)
    commits = int(count) if rc == 0 and count.strip().isdigit() else 0
    what = (f'{commits} server-side commit{"" if commits == 1 else "s"}'
            if commits else f'{len(files)} server-side file{"" if len(files) == 1 else "s"}')
    out.update(
        stale=True, commits=commits, files_changed=len(files), files=files[:8],
        message=(f'The running server started at {_started_commit[:8]} and the checkout '
                 f'is now at {head[:8]}: {what} not live until a restart.'))
    return out


def status() -> dict:
    """``{'stale': bool, ...}``. Cached briefly. Never raises."""
    global _cache, _cached_at
    with _lock:
        if not _started_commit:
            return {'stale': False}
        now = time.monotonic()
        if _cache and now - _cached_at < _CACHE_S:
            return dict(_cache)
        try:
            result = _check()
        except Exception as e:
            _log(f'[stale-code] check failed: {e}')
            result = {'stale': False, 'error': 'check failed'}
        _cache, _cached_at = result, now
        return dict(result)


def agent_line(project_id: str) -> str:
    """One line for an agent working on this install's own source, else ''.

    Other projects' agents get nothing: their merges do not feed this process.
    Never raises.
    """
    try:
        st = status()
        if not st.get('stale') or not project_id or _load_project is None:
            return ''
        path = (_load_project(project_id) or {}).get('project_path') or ''
        if not path or Path(path).resolve() != _app_dir.resolve():  # type: ignore[union-attr]
            return ''
        return (f"--- RUNNING CODE IS OLD ---\n{st['message']} Do not report merged "
                f"server changes as live, and do not verify them against the running server.")
    except Exception as e:
        _log(f'[stale-code] agent line failed: {e}')
        return ''
