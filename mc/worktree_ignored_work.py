"""Detect ignored agent output before automatic worktree deletion.

Keep original files in place rather than making cleanup depend on an archive.
Git collapses ignored directories; inspect those without traversing links or
dependency/build caches. `_scratch` has its own verified archive at removal.
A root AGENTS.md / GEMINI.md / QWEN.md that carries the context sync's marker is
generated from CLAUDE.md, the same rule `vendor_mirror_dirty` applies when the
project does not ignore those names.
Inspection failures propagate so the teardown guard can fail closed.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Iterable

from mc.vendor_context_sync import MARKER_PREFIX
from mc.vendor_mirror_dirty import MIRROR_NAMES

_CACHE_DIRS = frozenset({
    '__pycache__', '.pytest_cache', 'node_modules', '.venv', 'venv',
    '.mypy_cache', '.ruff_cache', '.tox', '.nox', '.cache', '.eggs',
    'dist', 'build',
})
_CACHE_SUFFIXES = {'.pyc', '.pyo'}


def _is_generated_mirror(wt: Path, rel: Path) -> bool:
    if str(rel) not in MIRROR_NAMES:
        return False
    marker = MARKER_PREFIX.encode('utf-8')
    with (wt / rel).open('rb') as stream:
        return stream.read(len(marker)) == marker


def has_ignored_work(wt: Path, shared_runtime: Iterable[str], *,
                     is_link: Callable[[str], bool]) -> bool:
    """True for any ignored file outside runtime, caches and archived scratch.

    Directory links/junctions are never followed: removal severs them without
    deleting their targets. Unknown ignored directories are inspected, not
    assumed disposable. Empty directories alone do not count as work.
    """
    excluded = tuple(Path(rel).parts for rel in (*shared_runtime, '_scratch'))

    def disposable(rel: Path) -> bool:
        parts = rel.parts
        return (any(parts[:len(prefix)] == prefix for prefix in excluded)
                or any(part in _CACHE_DIRS for part in parts)
                or rel.suffix in _CACHE_SUFFIXES)

    # project_sync.git_run strips stdout, which corrupts a first filename
    # beginning with whitespace. Preserve NUL-delimited paths byte-for-byte.
    result = subprocess.run([
        'git', 'ls-files', '--others', '--ignored', '--exclude-standard',
        '--directory', '--no-empty-directory', '-z',
    ], cwd=wt, capture_output=True, stdin=subprocess.DEVNULL, timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise OSError('cannot inspect ignored work: '
                      + os.fsdecode(result.stderr).strip())
    output = os.fsdecode(result.stdout)

    pending = [Path(name) for name in output.split('\0') if name]
    while pending:
        rel = pending.pop()
        if disposable(rel):
            continue
        # Check ancestors too: Git versions differ in how junctions are listed.
        if any(is_link(str(wt / Path(*rel.parts[:n])))
               for n in range(1, len(rel.parts) + 1)):
            continue
        path = wt / rel
        if not path.is_dir():
            if _is_generated_mirror(wt, rel):
                continue
            return True
        with os.scandir(path) as entries:
            pending.extend(rel / entry.name for entry in entries)
    return False
