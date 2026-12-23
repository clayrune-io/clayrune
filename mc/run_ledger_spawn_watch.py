"""Backstop of the run ledger: notices a vendor CLI started by code that did
not record it.

Python raises an audit event for every `subprocess.Popen` in the process, so a
new call site cannot avoid this by importing or wrapping subprocess another
way. When the program is a vendor CLI and no recorded run is open, a row is
written with source='spawn_watch' and the calling function as its feature. Its
end is not known. Version and login checks are counted, one row an hour.

Only the program name and the first few words of its arguments are looked at,
and none of them is stored: a prompt can be in there.
"""
from __future__ import annotations

import re
import sys
import threading
from typing import Any, Optional

from mc import run_ledger
from mc.core import _log

VENDOR_CLIS = {'claude': 'claude', 'codex': 'codex', 'gemini': 'gemini', 'qwen': 'qwen',
               'opencode': 'opencode', 'goose': 'goose', 'aider': 'aider',
               'kiro': 'kiro', 'kiro-cli': 'kiro'}
_PACKAGES = (('claude-code', 'claude'), ('gemini-cli', 'gemini'), ('qwen-code', 'qwen'),
             ('opencode-ai', 'opencode'))
_LAUNCHERS = {'cmd', 'node', 'python', 'python3', 'pythonw', 'py', 'bash', 'sh', 'env', 'npx'}
# First argument words that cannot reach a model.
_NO_MODEL = {'--version', '-v', '-V', 'version', '--help', 'help', 'login', 'logout', 'auth', 'mcp',
             'app-server', 'update', 'upgrade', 'doctor', 'models', 'config', 'whoami', 'configure',
             'extensions', 'plugin', 'info'}
_WORD = re.compile(r'"([^"]*)"|(\S+)')

_installed = False
_install_lock = threading.Lock()
_busy = threading.local()


def installed() -> bool:
    return _installed


def install() -> None:
    """Once per process; an audit hook cannot be removed, so it asks
    `run_ledger.enabled()` on every event."""
    global _installed
    with _install_lock:
        if not _installed:
            sys.addaudithook(_hook)
            _installed = True


def _words(executable: Any, args: Any) -> list[str]:
    if isinstance(args, (str, bytes)):
        text = args.decode('utf-8', 'replace') if isinstance(args, bytes) else args
        found = [m.group(1) if m.group(1) is not None else m.group(2)
                 for m, _ in zip(_WORD.finditer(text[:4000]), range(6))]
    else:
        try:
            found = [str(a) for a in list(args)[:6]]
        except TypeError:
            found = []
    return found or ([str(executable)] if executable else [])


def _program(word: str) -> tuple[str, str]:
    path = word.strip('"').replace('\\', '/').lower()
    name = path.rsplit('/', 1)[-1]
    return path, re.sub(r'\.(exe|cmd|bat|ps1|js|mjs|cjs|py)$', '', name)


def identify(executable: Any, args: Any) -> Optional[tuple[str, bool]]:
    """(vendor, may use a model) when this starts a vendor CLI, else None."""
    words = _words(executable, args)
    for i, word in enumerate(words):
        path, name = _program(word)
        vendor = VENDOR_CLIS.get(name) if (i == 0 or '/' in path or words[i - 1] in ('-m', '/c', '/C')
                                           or _program(words[i - 1])[1] in _LAUNCHERS) else None
        if vendor is None and '/' in path:
            vendor = next((v for part, v in _PACKAGES if f'/{part}/' in path), None)
        if vendor:
            rest = words[i + 1:i + 2]
            return vendor, not (rest and rest[0] in _NO_MODEL)
        if i == 0 and name not in _LAUNCHERS:
            return None
    return None


def _hook(event: str, args: tuple) -> None:
    if event != 'subprocess.Popen' or getattr(_busy, 'on', False):
        return
    _busy.on = True
    try:
        if not run_ledger.enabled():
            return
        found = identify(args[0], args[1])
        if not found:
            return
        vendor, uses_model = found
        run = run_ledger.current()
        if run is not None and not run.closed and run.provider == vendor:
            run.spawned = True
            return
        run_ledger.note_seen(vendor, uses_model=uses_model)
    except Exception as e:     # an audit hook that raises would refuse the spawn
        _log(f'[run-ledger] spawn watch failed: {type(e).__name__}: {e}', flush=True)
    finally:
        _busy.on = False

