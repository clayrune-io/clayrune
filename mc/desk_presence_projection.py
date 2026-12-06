"""Workspace projection of each project's product materials, memoised.

`GET /api/desk/workspace` lists every project with the names of the product
documents the Desk would read for it. Deriving that through
`desk_product_context.presence_materials` runs the read guard's `git check-ignore`
twice per document per project (plus a `git init --bare` for non-git projects) --
15 to 55 seconds for 24 projects on Windows. This module answers the same question
for all projects at once, from a cheap stat fingerprint, and recomputes only what
changed, across a small thread pool.

Scope is the PROJECTION only. `desk_read_guard` and what `product_context()` does
for a real agent read are untouched and uncached: that guard is a security
boundary. A cache miss here calls the real `product_context()`. Only paths and the
note are kept; document text is never held.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable

from mc import desk_product_context as _product

MAX_AGE_SECONDS = 10 * 60   # bounds staleness from rules this fingerprint cannot see (global excludes)
POOL_SIZE = 8

_lock = threading.Lock()
_cache: dict[str, tuple[Any, float, list[str], str | None]] = {}


def _now() -> float:
    return time.monotonic()


def _stat(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _ignore_chain(directory: str, seen: dict[str, tuple]) -> list[tuple]:
    """Every `.gitignore` from `directory` up to the repo toplevel (the first
    directory holding `.git`), or the filesystem root when there is none. A rule can
    live in any of them. The toplevel's `.git/info/exclude` rides along."""
    out: list[tuple] = []
    d = directory
    while True:
        entry = seen.get(d)
        if entry is None:
            has_git = os.path.lexists(os.path.join(d, '.git'))
            entry = (d, _stat(os.path.join(d, '.gitignore')), has_git,
                     _stat(os.path.join(d, '.git', 'info', 'exclude')) if has_git else None)
            seen[d] = entry
        out.append(entry)
        parent = os.path.dirname(d)
        if entry[2] or parent == d:
            return out
        d = parent


def _fingerprint(project: dict, presence: dict) -> tuple | None:
    """Everything the projection depends on, by `stat` only. None = cannot tell,
    so the caller computes without caching."""
    try:
        root = os.path.realpath(str(project['project_path']))
        docs = presence.get('product_docs')
        valid = (docs is None or (isinstance(docs, list) and len(docs) <= _product.MAX_FILES
                                  and all(isinstance(p, str) for p in docs)))
        rels = (['README.md'] if docs is None else list(docs)) if valid else []
        seen: dict[str, tuple] = {}
        files: list[tuple] = []
        dirs: set[str] = {root}
        for rel in rels:
            lexical = os.path.normpath(os.path.join(root, rel))
            target = os.path.realpath(lexical)
            files.append((rel, target, _stat(target)))
            dirs.add(os.path.dirname(lexical))
            dirs.add(os.path.dirname(target))
        chains = [tuple(_ignore_chain(d, seen)) for d in sorted(dirs)]
        return (root, repr(docs), tuple(files), tuple(chains))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        return None


def _compute(project: dict) -> tuple[list[str], str | None]:
    context = _product.product_context(project)
    if not context:
        return [], None
    return [m['path'] for m in context['materials']], context.get('note')


def _shaped(presence: dict, paths: list[str], note: str | None) -> dict:
    return dict(presence, product_docs=presence.get('product_docs'),
                product_materials=paths, product_materials_note=note)


def _one(project: dict | None, presence: dict) -> dict:
    if not project or not project.get('project_path'):
        return _shaped(presence, [], None)
    pid = project.get('id') or ''
    key = _fingerprint(project, presence) if pid else None
    if key is not None:
        with _lock:
            hit = _cache.get(pid)
        if hit and hit[0] == key and _now() < hit[1]:
            return _shaped(presence, list(hit[2]), hit[3])
    paths, note = _compute(project)
    if key is not None:
        with _lock:
            _cache[pid] = (key, _now() + MAX_AGE_SECONDS, list(paths), note)
    return _shaped(presence, paths, note)


def presence_projections(items: Iterable[tuple[dict | None, dict]]) -> list[dict]:
    """`[(project, presence), ...]` -> the dicts `presence_materials(project,
    presence)` would return, in order. Hits cost a handful of `stat` calls; misses
    run in a pool of `POOL_SIZE`."""
    rows = list(items)
    if len(rows) <= 1:
        return [_one(p, pres) for p, pres in rows]
    with ThreadPoolExecutor(max_workers=POOL_SIZE) as pool:
        return list(pool.map(lambda row: _one(*row), rows))


def clear() -> None:
    with _lock:
        _cache.clear()
