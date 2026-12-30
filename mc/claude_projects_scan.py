"""Find the projects a user already works on in Claude Code (backlog ba3b73f9).

A new Clayrune install starts with an empty project grid even though
`~/.claude/projects/` already records every folder the user has run `claude` in.
Skills, MCP servers and settings need no import (Clayrune reads `~/.claude`
directly); projects are the cold part. This module turns that directory into a
DRY-RUN list of candidates. It registers nothing and never writes to `~/.claude`.

For each `~/.claude/projects/<encoded>/` it reads the real folder from the
`cwd` field of the newest transcript rather than decoding the directory name
(the encoding turns every non-alphanumeric into `-`, so `my-app` and `my_app`
and `my/app` are indistinguishable once encoded).

A candidate is kept only when its folder
  * still exists on disk,
  * is not already a registered project,
  * is not a Clayrune agent worktree (`.clayrune/agents/<id>`),
  * is not the Clayrune install itself (the same refusal "add project" makes),
  * is not the home directory or a filesystem root (the folder `claude` was
    launched from when it was used as a general chat, never a project).
`scan()` returns what it dropped as counts, so the UI can say "3 folders no
longer exist" instead of silently hiding them.
"""
from __future__ import annotations

import json
import os
import re
from itertools import islice
from pathlib import Path
from typing import Iterable, Optional

from mc.project_import_about import claude_chat_title
from mc.project_import_scan import FolderFilters, ScanHistory, encode_claude_path, folder_key, scan_result

# A transcript line can carry a pasted image (megabytes). The `cwd` of a session
# is on its first message lines, so only the head of the file is ever read.
_HEAD_BYTES = 256 * 1024
# How many of a folder's newest transcripts to try before giving up on a cwd.
_MAX_TRANSCRIPTS_TRIED = 5
_CWD_RE = re.compile(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"')
# Encoded `.clayrune/agents/` marker inside a transcript directory name.
_WORKTREE_DIR_MARK = '--clayrune-agents-'


def default_claude_home() -> Path:
    """Claude Code's transcript store, via the one definition the runtime uses."""
    from mc.agent_runtime import _CLAUDE_HOME  # lazy: keep this module leaf-level
    return _CLAUDE_HOME


def _cwds_in_head(transcript: Path) -> list:
    """Distinct `cwd` values in the first _HEAD_BYTES of a transcript, in order."""
    try:
        with open(transcript, 'rb') as fh:
            head = fh.read(_HEAD_BYTES).decode('utf-8', errors='replace')
    except OSError:
        return []
    seen: list = []
    for m in _CWD_RE.finditer(head):
        try:
            val = json.loads('"' + m.group(1) + '"')
        except ValueError:
            continue
        if isinstance(val, str) and val and val not in seen:
            seen.append(val)
    return seen


def _folder_cwd(dir_name: str, transcripts_newest_first: list) -> Optional[str]:
    """The folder a transcript dir belongs to, from the newest transcript that
    names one. A session can `cd` after it starts, so when several cwds appear
    the one whose encoding IS the directory name wins (that is the folder
    `claude` was launched in); otherwise the first one seen."""
    for t in transcripts_newest_first[:_MAX_TRANSCRIPTS_TRIED]:
        cwds = _cwds_in_head(t)
        if not cwds:
            continue
        for c in cwds:
            if encode_claude_path(c) == dir_name:
                return c
        return cwds[0]
    return None


def _excluded_history_dir(directory: Path, filters: FolderFilters) -> str | None:
    if not filters.might_be_excluded(directory.name):
        return None
    # Encoding is lossy: e.g. ".../Temp-files" and ".../Temp/files" collide.
    # Confirm the cwd from a few directory entries without listing or stamping
    # the full history. Fall back to the regular scan if no entry confirms it.
    try:
        with os.scandir(directory) as entries:
            for entry in islice(entries, _MAX_TRANSCRIPTS_TRIED):
                if not entry.name.endswith('.jsonl') or not entry.is_file():
                    continue
                for cwd in _cwds_in_head(Path(entry.path)):
                    if encode_claude_path(cwd).lower() == directory.name.lower():
                        return filters.excluded_reason(cwd, folder_key(cwd))
    except OSError:
        return None
    return None


def scan(*, claude_home: Optional[Path] = None,
         registered_paths: Iterable[str] = (),
         registered_ids: Iterable[str] = (),
         app_dir: Optional[Path] = None,
         home: Optional[Path] = None,
         allow_install_dir: bool = False) -> dict:
    """Return the Claude-only dry-run list."""
    filters = FolderFilters(registered_paths=registered_paths, app_dir=app_dir,
                            home=home, allow_install_dir=allow_install_dir)
    return scan_result([scan_history(filters, claude_home=claude_home)], registered_ids)


def scan_history(filters: FolderFilters, *, claude_home: Path | None = None) -> ScanHistory:
    root = Path(claude_home) if claude_home is not None else default_claude_home()
    history = ScanHistory()
    skipped = history.skipped

    try:
        dirs = [d for d in root.iterdir() if d.is_dir()]
    except FileNotFoundError:
        return history

    for d in dirs:
        # Clayrune makes one transcript dir per agent worktree; its encoded name
        # carries `--clayrune-agents-`, so drop it before any glob/stat/read.
        # The cwd check below still catches a worktree under another spelling.
        if _WORKTREE_DIR_MARK in d.name.lower():
            skipped['worktree'] += 1
            continue
        excluded = _excluded_history_dir(d, filters)
        if excluded:
            skipped[excluded] += 1
            continue
        try:
            transcripts = [f for f in d.glob('*.jsonl') if f.is_file()]
            stamped = sorted(((f.stat().st_mtime, f) for f in transcripts),
                             key=lambda t: t[0], reverse=True)
        except OSError:
            skipped['no_cwd'] += 1
            continue
        if not stamped:
            continue  # no sessions recorded: nothing to import
        cwd = _folder_cwd(d.name, [f for _, f in stamped])
        if not cwd:
            skipped['no_cwd'] += 1
            continue
        key = folder_key(cwd)
        reason = filters.skip_reason(cwd, key)
        if reason:
            skipped[reason] += 1
            continue
        about = claude_chat_title([f for _, f in stamped[:_MAX_TRANSCRIPTS_TRIED]], _HEAD_BYTES)
        history.add(key, cwd, stamped[0][0], len(stamped), {'claude'}, about)
    return history
