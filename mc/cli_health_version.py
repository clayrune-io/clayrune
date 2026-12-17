"""Cache successful local CLI version probes independently of auth state."""

from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
import subprocess
from threading import Lock
import time
from typing import Any


_TTL_SECONDS = 60
_LIMIT = 32
_guard = Lock()
_generation = 0
_cache: OrderedDict[tuple[Path, tuple[str, ...], int, int, int], tuple[float, str]] = OrderedDict()


@lru_cache(maxsize=_LIMIT)
def _probe_lock(binary: Path):
    return Lock()


def clear() -> None:
    global _generation
    with _guard:
        _generation += 1
        _cache.clear()


def read_version(command: list[str], binary: Path | None, *, timeout: int,
                 creationflags: int, startupinfo: Any) -> str | None:
    def probe() -> tuple[str | None, bool]:
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=timeout, creationflags=creationflags,
                                startupinfo=startupinfo)
        lines = (result.stdout or result.stderr or '').strip().splitlines()
        return (lines[0] if lines else None), result.returncode == 0

    if binary is None:
        return probe()[0]
    with _probe_lock(binary):
        try:
            identity = binary.stat()
        except OSError:
            # Preserve the probe's diagnostic if the executable disappeared.
            return probe()[0]
        key = (binary, tuple(command), identity.st_ino, identity.st_mtime_ns, identity.st_size)
        with _guard:
            cached = _cache.get(key)
            if cached and time.monotonic() - cached[0] < _TTL_SECONDS:
                _cache.move_to_end(key)
                return cached[1]
            generation = _generation
        version, ok = probe()
        with _guard:
            if ok and version and generation == _generation:
                _cache[key] = (time.monotonic(), version)
                _cache.move_to_end(key)
                if len(_cache) > _LIMIT:
                    _cache.popitem(last=False)
        return version
