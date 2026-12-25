"""Put a copy of a skill folder in place without a moment with no skill.

(MC-1179 pass 03, S4.2.) Overwriting a skill used to be `rmtree` then
`copytree`: a copy that failed half way left no skill at all, and the copy
followed symbolic links out of the source folder.

`install_dir` copies into a work folder beside the target first, then swaps:
the old skill is moved aside, the new one moved in, the old one removed. A
failure before the new one is in place leaves the old skill exactly as it was.

The work folder is `<parent>/.<name>.swap-<id>/` with the copy in `new/` and
the old skill in `old/`. It never has a `SKILL.md` of its own, so a listing of
the skills folder (or the vendor CLI reading it) does not see it as a skill,
during the copy or after a crash.

Symbolic links and junctions in the source are not followed: each one is
skipped and logged, whether it points at a file or a folder.
"""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from mc.core import _log


def _is_link(path: str) -> bool:
    # isjunction: Python 3.12 and later; always False off Windows.
    return os.path.islink(path) or getattr(os.path, 'isjunction', lambda _p: False)(path)


def install_dir(src_dir: Path, target_dir: Path) -> list[str]:
    """Copy `src_dir` to `target_dir`, replacing a folder already there.

    Returns the links that were skipped, as paths relative to `src_dir`.
    Raises what the copy or the swap raised; in that case `target_dir` holds
    what it held before the call.
    """
    src_dir, target_dir = Path(src_dir), Path(target_dir)
    skipped: list[str] = []

    def _skip_links(folder: str, names: list[str]) -> list[str]:
        links = [n for n in names if _is_link(os.path.join(folder, n))]
        for name in links:
            rel = os.path.relpath(os.path.join(folder, name), src_dir).replace(os.sep, '/')
            skipped.append(rel)
            _log(f'[skills] link not copied into {target_dir.name}: {rel}', flush=True)
        return links

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    work = target_dir.parent / f'.{target_dir.name}.swap-{uuid.uuid4().hex[:8]}'
    incoming, outgoing = work / 'new', work / 'old'
    work.mkdir()
    try:
        shutil.copytree(src_dir, incoming, ignore=_skip_links)
        had_old = target_dir.exists()
        if had_old:
            os.replace(target_dir, outgoing)
        try:
            os.replace(incoming, target_dir)
        except Exception:
            if had_old:
                os.replace(outgoing, target_dir)
            raise
    except Exception:
        _remove_work(work)
        raise
    _remove_work(work)
    return skipped


def _remove_work(work: Path) -> None:
    """Best effort: the skill is already settled either way."""
    try:
        shutil.rmtree(work)
    except Exception as e:
        _log(f'[skills] could not remove work folder {work}: {e}', flush=True)
