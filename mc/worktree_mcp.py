"""Worktree-local MCP paths must never become source changes."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Callable

from mc import project_sync


def retarget_mcp(project: dict, wt: Path, *, log: Callable[[str], None]) -> bool:
    """Retarget the runtime copy, protecting tracked configs in THIS index only.

    skip-worktree keeps the original index blob while excluding local overrides
    from status and normal add/commit. Genuine config changes belong in the
    main checkout; existing staged/unstaged changes here must not be hidden.
    """
    path = wt / '.mcp.json'
    if not path.exists():
        return True
    marked = False
    try:
        base = str(Path(project.get('project_path') or '')).replace('\\', '/')
        if not project.get('project_path'):
            raise ValueError('missing project path')
        raw = path.read_text(encoding='utf-8')
        local = str(wt).replace('\\', '/')
        out = raw
        for source, target in ((base, local), (base.replace('/', '\\\\'),
                                              local.replace('/', '\\\\'))):
            # Prefer an already-local path to its shorter main-tree prefix.
            # Reusing a checkout must not nest its worktree path repeatedly.
            out = re.sub(re.escape(target) + '|' + re.escape(source),
                         lambda match: target, out)
        if out == raw:
            return True
        ok, entry = project_sync.git_run(str(wt), ['ls-files', '-v', '--', '.mcp.json'])
        if not ok:
            raise OSError(f'cannot inspect tracked MCP config: {entry}')
        if entry:
            ok, dirty = project_sync.git_run(str(wt), [
                'status', '--porcelain', '--untracked-files=no', '--', '.mcp.json',
            ])
            if not ok or dirty:
                raise OSError('refusing to hide existing tracked MCP config changes')
            if not entry.upper().startswith('S '):
                ok, msg = project_sync.git_run(str(wt), [
                    'update-index', '--skip-worktree', '--', '.mcp.json',
                ])
                if not ok:
                    raise OSError(f'cannot protect tracked MCP config: {msg}')
                marked = True
        path.write_text(out, encoding='utf-8')
        return True
    except Exception as exc:
        # A failed rewrite must not leave an otherwise ordinary config hidden.
        if marked:
            ok, msg = project_sync.git_run(str(wt), [
                'update-index', '--no-skip-worktree', '--', '.mcp.json',
            ])
            if not ok:
                log(f'[worktree] MCP index protection rollback failed: {msg}')
        log(f'[worktree] mcp retarget failed: {exc}')
        return False
