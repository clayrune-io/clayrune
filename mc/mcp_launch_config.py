"""Shared validation and private launch artifacts for vendor MCP bridges."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Dict, Iterator, Mapping, Optional, Sequence

from mc.core import _log

Servers = Dict[str, Dict[str, Any]]
PREFIX = 'clayrune-mcp-'
PROFILE_SUFFIX = '.config.toml'


@dataclass
class _Launch:
    thread: int             # bridge and spawn run on one thread
    started: bool = False   # handed to a spawn: a process may read the file
    survives: bool = False  # that process outlives this server (agent shim)


# Every file this server wrote and has not deleted yet. Leftovers of a server
# that was killed are the startup sweep's job (mc/mcp_launch_sweep.py).
_owned_files: Dict[Path, _Launch] = {}
_owned_lock = threading.Lock()


def outside_repository(directory: Path) -> Path:
    """Launch configs can contain values; never write them under a repository."""
    directory = directory.resolve()
    if any((parent / '.git').exists() for parent in (directory, *directory.parents)):
        raise ValueError('Vendor configuration home is inside a repository; MCP launch refused')
    return directory


def servers_from_json(value: str) -> Optional[Servers]:
    """None retains native discovery; an explicit empty object means deny all.

    Refuse malformed launch input instead of silently inheriting the native fleet.
    Do not include configuration values in errors (they may contain credentials).
    """
    if not value or not value.strip():
        return None
    try:
        data = json.loads(value)
        servers = data['mcpServers']
        if not isinstance(servers, dict):
            raise ValueError()
        for name, spec in servers.items():
            if not isinstance(name, str) or not name or not isinstance(spec, dict):
                raise ValueError()
            transport = spec.get('type') or ('http' if 'httpUrl' in spec else
                                           'sse' if 'sseUrl' in spec else
                                           'stdio' if spec.get('command') else 'http')
            if transport not in ('stdio', 'http', 'sse'):
                raise ValueError()
            if transport == 'stdio':
                if not isinstance(spec.get('command'), str) or not spec['command']:
                    raise ValueError()
                if not isinstance(spec.get('args', []), list) or not all(
                        isinstance(arg, str) for arg in spec.get('args', [])):
                    raise ValueError()
            elif not isinstance(spec.get('url') or spec.get('httpUrl') or spec.get('sseUrl'), str):
                raise ValueError()
            for key in ('env', 'headers'):
                if not isinstance(spec.get(key, {}), dict) or not all(
                        isinstance(k, str) and isinstance(v, str)
                        for k, v in spec.get(key, {}).items()):
                    raise ValueError()
        return servers
    except (KeyError, TypeError, ValueError):
        raise ValueError('Invalid resolved MCP launch configuration') from None


def transport(spec: Mapping[str, Any]) -> str:
    return str(spec.get('type') or ('http' if 'httpUrl' in spec else
                                  'sse' if 'sseUrl' in spec else
                                  'stdio' if spec.get('command') else 'http'))


def remote_url(spec: Mapping[str, Any]) -> str:
    return str(spec.get('url') or spec.get('httpUrl') or spec.get('sseUrl') or '')


def _own(path: Path) -> None:
    with _owned_lock:
        _owned_files[path] = _Launch(threading.get_ident())


def _named_in(argv: Any) -> list[Path]:
    """Owned files this command line selects: by path (Goose), by profile name
    (Codex) or by agent name (Kiro). mkstemp names are unique per launch."""
    if not isinstance(argv, (list, tuple)):
        return []
    words = [str(word) for word in argv if PREFIX in str(word)]
    if not words:
        return []
    with _owned_lock:
        owned = list(_owned_files)
    return [path for path in owned
            if any(path.name.split('.', 1)[0] in word for word in words)]


def _delete(paths: Sequence[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:  # still owned: the exit hook tries again
            _log(f'[mcp-launch] could not delete {path.name}: {exc}', flush=True)
        else:
            with _owned_lock:
                _owned_files.pop(path, None)


def mark_started(argv: Any, *, survives: bool = False) -> None:
    """Called right before the OS is asked to start `argv`."""
    for path in _named_in(argv):
        with _owned_lock:
            launch = _owned_files.get(path)
            if launch is not None:
                launch.started, launch.survives = True, survives


def run_ended(argv: Any) -> None:
    """The process started with `argv` has exited: nothing reads its file now."""
    _delete(_named_in(argv))


@contextmanager
def discard_if_not_started() -> Iterator[None]:
    """Around a launch (also usable as a decorator): when it is refused before a
    process exists, delete the file it wrote. A spawn that failed in a way that
    may have left a process keeps its file."""
    try:
        yield
    except BaseException:
        me = threading.get_ident()
        with _owned_lock:
            unused = [path for path, launch in _owned_files.items()
                      if launch.thread == me and not launch.started]
        _delete(unused)
        raise


def private_json(data: Any, *, directory: Optional[Path] = None,
                 prefix: str = PREFIX, name_key: str = '') -> Path:
    """Exclusive, launch-owned file outside the source tree; never replace a user file."""
    directory = outside_repository(directory or Path(tempfile.gettempdir()))
    directory.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=prefix, suffix='.json', dir=directory)
    path = Path(filename)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            if name_key:
                data = {**data, name_key: path.stem}
            json.dump(data, stream, ensure_ascii=True)
        _own(path)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def private_text(data: str, directory: Path, suffix: str) -> Path:
    directory = outside_repository(directory)
    directory.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=PREFIX, suffix=suffix, dir=directory)
    path = Path(filename)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(data)
        _own(path)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _cleanup() -> None:
    with _owned_lock:
        paths = [path for path, launch in _owned_files.items() if not launch.survives]
    _delete(paths)


atexit.register(_cleanup)
