"""Worktree-local MCP paths must never become source changes."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Callable

from mc import project_sync


def _rewrite(raw: str, base: str, wt: Path) -> str:
    local = str(wt).replace('\\', '/')
    out = raw
    for source, target in ((base, local), (base.replace('/', '\\\\'),
                                          local.replace('/', '\\\\'))):
        # Prefer an already-local path to its shorter main-tree prefix.
        # Reusing a checkout must not nest its worktree path repeatedly.
        out = re.sub(re.escape(target) + '|' + re.escape(source),
                     lambda match: target, out)
    return out


def _protect_existing(wt: Path, raw: str, base: str, log: Callable[[str], None]) -> None:
    """Hide an already-retargeted tracked config, but only when retargeting is
    its sole difference from the index. Any other edit stays visible. Never
    raises: on failure the file is left dirty, not hidden."""
    try:
        ok, entry = project_sync.git_run(str(wt), ['ls-files', '-v', '--', '.mcp.json'])
        if not ok or not entry or entry.upper().startswith('S '):
            return
        ok, blob = project_sync.git_run(str(wt), ['show', ':.mcp.json'])
        if not ok:
            return
        want = _rewrite(blob, base, wt).replace('\r\n', '\n').strip()
        if want != raw.replace('\r\n', '\n').strip():
            return
        ok, msg = project_sync.git_run(str(wt), [
            'update-index', '--skip-worktree', '--', '.mcp.json'])
        if not ok:
            log(f'[worktree] cannot protect existing MCP config: {msg}')
    except Exception as exc:
        log(f'[worktree] existing MCP config protection skipped: {exc}')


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
        out = _rewrite(raw, base, wt)
        if out == raw:
            _protect_existing(wt, raw, base, log)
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
