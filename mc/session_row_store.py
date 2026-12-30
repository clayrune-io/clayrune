"""Keep parsed transcript list rows across a server restart (MC-1263).

`ClaudeRuntime.list_sessions()` holds one row per transcript in memory, keyed by
(mtime, size). A restart emptied it, and the first chat list and agent log then
re-read every transcript they cover (690 files, 1.8 GB on this project's own
tracker, 16 s with nothing else running). This writes those rows to
``~/.clayrune/session_row_cache.json`` and reads them back.

Correct rows win over fast rows:

* a row is used only for a file that the directory scan finds NOW with the
  same mtime and size, so an edited or deleted transcript is never served from
  the store (a deleted one is also dropped from the file at the next flush);
* off-the-record and forgotten conversations are never written, and a new mark
  (which is what Forget makes) removes them from the file at once. An
  unreadable registry means nothing is written and the file is removed;
* a file of another format, from other parser code, or that does not parse is
  ignored and rebuilt.
"""

import json
import os
import threading
from pathlib import Path
from typing import Any, Callable

from mc.core import _atomic_write_text, _log

FORMAT = 1
# A live chat keeps the cache dirty and each write is the whole file (~10 MB), so
# writes are spaced out; a row missed by a restart only costs that one re-read.
FIRST_FLUSH_SECONDS = 30.0
FLUSH_SECONDS = 180.0


class RowStore:
    """`cache` is {transcript path: (mtime, size, row)}, owned by the caller."""

    def __init__(self, *, cache_fn: Callable[[], dict], path_fn: Callable[[], Path],
                 registry_fn: Callable[[], 'dict | None'],
                 owner_ids_fn: Callable[[str], list], parser_fn: Callable[[], str]):
        self._cache_fn = cache_fn
        self._path_fn = path_fn
        self._registry_fn = registry_fn
        self._owner_ids_fn = owner_ids_fn
        self._parser_fn = parser_fn
        self._lock = threading.RLock()
        self._loaded_from: 'Path | None' = None
        self._written: set = set()      # transcript paths the file holds
        self._dirty = False
        self._worker: 'threading.Thread | None' = None
        self._stop = threading.Event()

    def changed(self) -> None:
        """A transcript was parsed: the file is behind the cache."""
        self._dirty = True

    def _read(self, path: Path) -> dict:
        """The stored rows, or {} for a missing, corrupt or out-of-date file."""
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data['format'] != FORMAT or data['parser'] != self._parser_fn():
                return {}
            return {key: (float(mtime), int(size), dict(row))
                    for key, (mtime, size, row) in data['rows'].items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            _log(f'[session-row-store] ignoring {path.name}: {e}')
            return {}

    def _discard(self, path: Path) -> None:
        self._written = set()
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            _log(f'[session-row-store] could not remove {path.name}: {e}')

    def _write(self, path: Path, rows: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, json.dumps(
                {'format': FORMAT, 'parser': self._parser_fn(), 'rows': rows},
                separators=(',', ':')))
            self._written = set(rows)
        except (OSError, ValueError) as e:
            _log(f'[session-row-store] write failed: {e}')
            # A stale file may still hold rows this write was removing.
            self._discard(path)

    def _on_record(self, rows: dict, registry: dict) -> dict:
        return {key: value for key, value in rows.items()
                if not any(i in registry for i in self._owner_ids_fn(key))}

    def load_once(self) -> None:
        """Fill the in-memory cache from disk, once per process and file."""
        path = self._path_fn()
        if self._loaded_from == path:
            return
        with self._lock:
            if self._loaded_from == path:
                return
            stored = self._read(path)
            registry = self._registry_fn()
            if registry is None:
                self._discard(path)
            else:
                rows = self._on_record(stored, registry)
                if len(rows) != len(stored):
                    self._write(path, rows)
                else:
                    self._written = set(rows)
                cache = self._cache_fn()
                for key, value in rows.items():
                    cache.setdefault(key, value)
            self._loaded_from = path

    def flush(self) -> bool:
        """Write the cache if it moved on from the file. True if it wrote."""
        with self._lock:
            path = self._path_fn()
            gone = any(not os.path.exists(key) for key in self._written)
            if not self._dirty and not gone:
                return False
            self._dirty = False
            registry = self._registry_fn()
            if registry is None:
                self._discard(path)
                return False
            rows = {key: value for key, value in list(self._cache_fn().items())
                    if os.path.exists(key)}
            self._write(path, self._on_record(rows, registry))
            return True

    def forget(self, session_ids) -> None:
        """Remove these conversations from the file now (they were just marked
        off the record)."""
        ids = set(session_ids)
        with self._lock:
            path = self._path_fn()
            stored = self._read(path)
            if not stored:
                # Unreadable or out-of-date text is not proof of absence.
                if path.exists():
                    self._discard(path)
                return
            rows = self._on_record(stored, dict.fromkeys(ids))
            if len(rows) != len(stored):
                self._write(path, rows)

    def start(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._stop.clear()
            self._worker = threading.Thread(target=self._loop, name='session-row-store', daemon=True)
            self._worker.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        delay = FIRST_FLUSH_SECONDS
        while not self._stop.wait(delay):
            delay = FLUSH_SECONDS
            try:
                self.flush()
            except Exception as e:
                _log(f'[session-row-store] flush failed: {e}')


def parser_fingerprint(*modules: Any) -> str:
    """Identifies the code that builds a row, so an update that changes parsing
    re-reads the transcripts instead of keeping rows the old code made."""
    import hashlib
    import sys
    digest = hashlib.sha256()
    for module in modules:
        try:
            digest.update(Path(module.__file__).read_bytes())
        except OSError:
            # Frozen build: no source file. The executable changes per release.
            stat = os.stat(sys.executable)
            digest.update(f'{stat.st_mtime_ns}:{stat.st_size}'.encode())
    return digest.hexdigest()


# MC-1319 changed Codex listing code in agent_runtime.py while leaving the
# Claude row parser identical to 53099739. Reuse the preceding source cache
# only for these audited bytes (LF and CRLF). Other builds keep their normal
# fingerprint, so a later parser change will still discard old rows.
_CLAUDE_PARSER_COMPATIBILITY = {
    'ec239e3298b33bfd1a86fa7588b5eab07aabddf082e8de4abf29646daea717b9':
        '09ce786b45f1e72f05d097c51762848315f47b3ec71016957a6d107f3056ad93',
    '88a372addff81ce539eb6e67105264945f2cea57bb0b696fe7744d7c3d14e1b4':
        '05474640982ece81f9a433206ae22ece57a5115b3410e0b4a8cb1e27ae66ff58',
}


def claude_parser_fingerprint(module: Any) -> str:
    actual = parser_fingerprint(module)
    return _CLAUDE_PARSER_COMPATIBILITY.get(actual, actual)
