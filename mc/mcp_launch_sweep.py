"""Delete per-launch MCP settings files that a killed server left behind.

`mcp_launch_config` deletes each file when its own run ends. A server that is
killed or crashes cannot, and the files copy an MCP server's `env` and `headers`.
This runs once per server start and deletes a file only when ALL of these hold:

  * it lies in the directory its bridge writes to and has exactly the name that
    bridge's mkstemp call produces, and it is a regular file, not a link;
  * it was last written more than MIN_AGE_S ago;
  * no running process names it on its command line. A run started by another
    Clayrune, or one that outlived the killed server, is still found that way:
    all three engines get the file by name in argv.

When the processes cannot be listed, nothing is deleted. Only counts are logged.
OpenCode gets its settings through the environment and has no file.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Callable, Iterator, List, Mapping, Optional, Tuple

from mc.core import _log
from mc.mcp_launch_config import PREFIX, PROFILE_SUFFIX

MIN_AGE_S = 24 * 3600
_ENGINES = ('codex', 'goose', 'kiro')
# Codex's Windows service always hides its arguments and never reads a profile.
_NOT_A_RUN = ('codex-windows-sandbox-service',)


def _targets(env: Mapping[str, str]) -> List[Tuple[Path, str]]:
    """(directory, suffix) as each bridge resolves them at launch."""
    home = Path.home()
    return [(Path(env.get('CODEX_HOME') or home / '.codex'), PROFILE_SUFFIX),
            (Path(env.get('KIRO_HOME') or home / '.kiro') / 'agents', '.json'),
            (Path(tempfile.gettempdir()), '.json')]


def command_lines() -> Optional[List[str]]:
    """Command line of every running process; None when that is not known."""
    if sys.platform == 'win32':
        from mc.process_sweep import list_processes
        procs = list_processes()
        if not procs:
            return None
        # An engine started by a more privileged server hides its arguments.
        hidden = [str(p['name'] or '').lower() for p in procs if not p['cmdline']]
        if any(name.startswith(_ENGINES) and not name.startswith(_NOT_A_RUN) for name in hidden):
            return None
        return [p['cmdline'] or '' for p in procs]
    try:
        result = subprocess.run(['ps', '-axww', '-o', 'command='], capture_output=True,
                                stdin=subprocess.DEVNULL, text=True, encoding='utf-8',
                                errors='replace', timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.splitlines() if not result.returncode and result.stdout else None


def _leftovers(directory: Path, suffix: str, before: float) -> Iterator[Path]:
    ours = re.compile(re.escape(PREFIX) + '[a-z0-9_]{8}' + re.escape(suffix))
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if (ours.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
                        and entry.stat(follow_symlinks=False).st_mtime < before):
                    yield Path(entry.path)
    except FileNotFoundError:
        return
    except OSError as exc:
        _log(f'[mcp-launch] cannot read a settings directory: {type(exc).__name__}', flush=True)


def sweep(*, env: Optional[Mapping[str, str]] = None, now: Optional[float] = None,
          running: Callable[[], Optional[List[str]]] = command_lines) -> Tuple[int, int]:
    """Returns (deleted, kept). Never raises for a file it cannot delete."""
    before = (time.time() if now is None else now) - MIN_AGE_S
    old = [path for directory, suffix in _targets(os.environ if env is None else env)
           for path in _leftovers(directory, suffix, before)]
    if not old:
        return 0, 0
    lines = running()
    if lines is None:
        _log(f'[mcp-launch] {len(old)} old settings file(s) kept: cannot list processes', flush=True)
        return 0, len(old)
    in_use = '\n'.join(line for line in lines if PREFIX in line)
    deleted = 0
    for path in old:
        if path.name.split('.', 1)[0] in in_use:
            continue
        try:
            path.unlink(missing_ok=True)
            deleted += 1
        except OSError as exc:
            _log(f'[mcp-launch] could not delete {path.name}: {type(exc).__name__}', flush=True)
    _log(f'[mcp-launch] old settings files: deleted={deleted} kept={len(old) - deleted}', flush=True)
    return deleted, len(old) - deleted
