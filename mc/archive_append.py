"""Append lines to a project's MEMORY_ARCHIVE.md without reading it back
(MC-1179 pass 03, ML26; closes the "strict archive read" remainder of ML19).

The archive is append-only cold storage. The writer used to read the whole
file as strict UTF-8, add the new lines and write the whole file again: 2.5 MB
read and rewritten per evicted entry on the reviewed install, and one
undecodable byte anywhere in the file failed every later eviction.

This writer opens the file in append mode. What it gives up is the atomic
whole-file replace: a crash in the middle of an append can leave a partial
last line. That is safe for two reasons, both on the read side:

  * the commit order writes the archive BEFORE the session log gives the
    lines up (mc/memory.py `_commit_managed_entry`, ML19), so a line cut short
    here is still in the log and is appended whole by the next commit;
  * the archive reader collapses the repeat
    (mc/memory.py `_mem_file_units` -> `_dedupe_archive_lines`).

The next append starts on a fresh line whatever the last one left behind.

The caller holds the project's memory write lock. Stdlib only.
"""
from __future__ import annotations

import os
from pathlib import Path

_SCAN_CHUNK = 1 << 16


def _has_header(path: Path, header: bytes) -> bool:
    """Is `header` anywhere in the file? Read as bytes in chunks and stopped at
    the first hit, which for a file this writer created is the first chunk."""
    keep = max(0, len(header) - 1)
    tail = b''
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(_SCAN_CHUNK)
            if not chunk:
                return False
            if header in tail + chunk:
                return True
            tail = chunk[-keep:] if keep else b''


def _ends_with_newline(path: Path) -> bool:
    with open(path, 'rb') as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            return True
        f.seek(-1, os.SEEK_END)
        return f.read(1) == b'\n'


def append_lines(path, lines, header: str) -> None:
    """Append `lines` to the archive at `path`, creating it with `header` on
    first write and adding `header` to an existing file that lacks it.

    File errors propagate, as they did from the read-modify-write this
    replaces; the caller's commit treats a failed archive write as a failed
    commit and the lines stay in the session log."""
    lines = [ln for ln in (lines or [])]
    if not lines:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = '\n'.join(lines) + '\n'
    if not path.exists() or path.stat().st_size == 0:
        lead = header + '\n'
    else:
        lead = '' if _ends_with_newline(path) else '\n'
        if not _has_header(path, header.encode('utf-8')):
            lead += '\n' + header + '\n'
    with open(path, 'a', encoding='utf-8') as f:
        f.write(lead + body)
        f.flush()
        os.fsync(f.fileno())
