"""Folder names under ~/.claude/projects for a project path (MC-1286).

The one encoder, used by mc.agent_runtime, mc.memory and mc.backup. Standalone:
no wired globals (mc.backup must work without mc.memory's wire()), so every
function takes the projects root it looks in.

The CLI's rule, measured on Claude Code 2.1.352 on Windows: every UTF-16 code
unit outside [A-Za-z0-9] becomes `-` (so a space, `_`, `.` or an accented
letter does, and a character outside the BMP gives two); a name over 200
characters is cut to 200 and gets `-<hash of the original path>`.

Clayrune used to replace only `:`, `\\` and `/`, so installs hold folders under
those older names too. Readers look at every name from dir_names(). The memory
writer follows memory_dir(): an older folder that holds data keeps being used,
and nothing is ever moved, merged or deleted.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Optional

from mc.core import _log

_MAX_NAME = 200
_NOT_ALNUM = re.compile(r'[^A-Za-z0-9]')
_BASE36 = '0123456789abcdefghijklmnopqrstuvwxyz'
# Said once per process: the memory path is resolved many times a turn.
_reported: set[tuple[str, ...]] = set()


def _resolve(project_path) -> Optional[str]:
    if not project_path:
        return None
    try:
        return str(Path(project_path).resolve())
    except Exception as e:
        _log(f'[claude-paths] could not resolve {project_path!r}: {e}')
        return None


def _hash(text: str) -> str:
    """The CLI's long-name suffix: h*31 + code unit over UTF-16, kept to a
    signed 32-bit int, absolute value in base 36."""
    data = text.encode('utf-16-le', 'surrogatepass')
    h = 0
    for i in range(0, len(data), 2):
        h = (h * 31 + data[i] + (data[i + 1] << 8)) & 0xFFFFFFFF
    n = 0x100000000 - h if h >= 0x80000000 else h
    out = ''
    while True:
        n, digit = divmod(n, 36)
        out = _BASE36[digit] + out
        if not n:
            return out


def _cli_name(resolved: str) -> str:
    name = _NOT_ALNUM.sub(lambda m: '--' if ord(m[0]) > 0xFFFF else '-', resolved)
    if len(name) <= _MAX_NAME:
        return name
    return f'{name[:_MAX_NAME]}-{_hash(resolved)}'


def encode(project_path) -> Optional[str]:
    """The folder name the CLI uses for this path, or None for an empty or
    unresolvable one."""
    resolved = _resolve(project_path)
    return None if resolved is None else _cli_name(resolved)


def dir_names(project_path) -> list[str]:
    """Every folder name that may hold this project's data: the CLI's own name
    first, then the names Clayrune used before. Deduped."""
    resolved = _resolve(project_path)
    if resolved is None:
        return []
    old = resolved.replace(':', '-').replace('\\', '-').replace('/', '-')
    names = [
        _cli_name(resolved),
        # macOS can hand back decomposed accents; a composed cwd encodes
        # differently. Read candidate only.
        _cli_name(unicodedata.normalize('NFC', resolved)),
        old,
        old.replace('_', '-'),
        old.replace('.', '-'),
        old.replace('_', '-').replace('.', '-'),
    ]
    return list(dict.fromkeys(names))


def _index_mtime(memory: Path) -> Optional[float]:
    """mtime of a non-empty MEMORY.md, else None."""
    try:
        st = (memory / 'MEMORY.md').stat()
    except OSError:
        return None
    return st.st_mtime if st.st_size else None


def _holds_files(memory: Path) -> bool:
    try:
        return any(p.is_file() for p in memory.iterdir())
    except OSError:
        return False


def memory_dirs_with_data(home: Path, project_path) -> list[Path]:
    """This project's `memory/` folders that hold anything, the one to use
    first. Order: newest non-empty MEMORY.md; then folders with other memory
    files but no index, the CLI's name before the older ones."""
    dirs = [home / n / 'memory' for n in dir_names(project_path)]
    indexed = [(mtime, d) for d in dirs if (mtime := _index_mtime(d)) is not None]
    indexed.sort(key=lambda pair: pair[0], reverse=True)  # stable: ties keep name order
    first = [d for _, d in indexed]
    return first + [d for d in dirs if d not in first and _holds_files(d)]


def memory_dir(home: Path, project_path) -> Optional[Path]:
    """The `memory/` folder to read and write. An existing folder with data
    wins over the CLI's name; the CLI's name is used when none has any. May not
    exist yet."""
    name = encode(project_path)
    if name is None:
        return None
    found = memory_dirs_with_data(home, project_path)
    if not found:
        return home / name / 'memory'
    if len(found) > 1:
        key = tuple(str(d) for d in found)
        if key not in _reported:
            _reported.add(key)
            _log(f'[claude-paths] {len(found)} memory folders hold data; using {found[0]} '
                 f'(newest MEMORY.md), left as they are: {", ".join(key[1:])}', level='warn')
    return found[0]
