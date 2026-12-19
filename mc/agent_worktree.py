"""Per-agent git worktree isolation — Phase 2 of the coordination layer.

Design: docs/COORDINATION_LAYER_DESIGN.md §5d + §11. Backlog b264200a
(isolation) composed with 9518ec62 (awareness).

Today every agent on a project shares ONE working tree, so two concurrent
agents editing the same file silently clobber each other — the loser's write
is gone with no error. This module gives each concurrent agent its own git
worktree + branch, which converts that silent data loss into a normal,
recoverable merge (clean when they touched different regions; a loud, abortable
CONFLICT when they touched the same lines — nothing lost either way).

Companion to ``project_sync.py`` and deliberately built on its primitives
(``git_run``'s argv-guarded subprocess wrapper, the ``ensure_worktree``
pattern). project_sync's worktree is ONE hidden per-INSTALL checkout for
cross-machine sync; this one is per-AGENT-SESSION and short-lived.

TWO NON-OBVIOUS REQUIREMENTS — both found empirically, both load-bearing:

  1. **A worktree only receives TRACKED files.** Everything gitignored stays
     behind: on this repo that is `.venv` (117 MB), `node_modules` (16 MB),
     `data/projects/` (the project records + backlog, 100+ files) and
     `config.json`. An agent dropped into a bare worktree cannot run the test
     suite, cannot import deps, and cannot read the backlog. So we **link**
     the runtime dirs back in (directory junctions on Windows — no admin
     needed — symlinks elsewhere). These are *shared runtime state*, not the
     source files agents conflict over, so sharing them is correct.

  2. **`.mcp.json` pins absolute paths.** The per-project filesystem MCP server
     is configured with the MAIN tree's absolute path. Copied verbatim into a
     worktree, the agent would edit the worktree via Edit/Bash while reading
     and writing the MAIN tree via MCP — a split brain strictly worse than the
     bug we're fixing. So we rewrite those paths to the worktree on create.

Everything here is best-effort and gated: a failure to build a worktree falls
back to the shared tree (today's behavior) rather than failing the dispatch.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import stat
import subprocess
import threading
from pathlib import Path
from typing import Callable, Iterable

import mc.cold_review_gate as _cold_gate
import mc.project_sync as _sync
import mc.vendor_mirror_dirty as _mirror_dirty
from mc.worktree_ignored_work import has_ignored_work

# ── Injected helpers (set by register()) ────────────────────────────────────

_log_activity = None
_load_project = None
_log = None
# MC-1029: returns the live entries of Clayrune's process registry. Set by
# agent_routes (which owns the registry); None = no registry, guard is a no-op.
_live_processes: Callable[[], Iterable[dict]] | None = None

# Runtime dirs that are gitignored but load-bearing for an agent. Linked into
# every worktree. Order matters only for readability. `data/projects` is nested
# (its parent `data/` IS tracked), which is why entries are relative paths, not
# bare names.
DEFAULT_SHARED_RUNTIME = (
    '.venv', 'venv', 'node_modules', 'data/projects', 'data/uploads',
    'config.json', 'data/settings.json',
    # `.mcp.json` is GITIGNORED, so it never reaches a worktree on its own —
    # without copying it the agent silently loses every per-project MCP server
    # (filesystem, browser). Copied (not linked) so retarget_mcp() can rewrite
    # its absolute paths without touching the main tree's file.
    '.mcp.json',
)

# Files git leaves in an otherwise-empty tracked directory. When a shared
# runtime path arrives as a real dir containing only these, it is a placeholder
# and we replace it with the junction; anything else we leave alone.
_PLACEHOLDERS = {'.gitkeep', '.gitignore'}

_IS_WINDOWS = platform.system() == 'Windows'
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

# A session id we mint worktree names from must never escape the worktree root.
_SAFE_ID = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def register(log_activity, load_project, log):
    """Inject server helpers — called once at startup."""
    global _log_activity, _load_project, _log
    _log_activity = log_activity
    _load_project = load_project
    _log = log


def _plog(msg: str) -> None:
    if _log:
        _log(msg)


def set_live_process_source(fn: Callable[[], Iterable[dict]] | None) -> None:
    """Inject the live process-registry snapshot used by `live_process_refs`."""
    global _live_processes
    _live_processes = fn


def _lock(project_id: str) -> threading.Lock:
    with _locks_guard:
        lk = _locks.get(project_id)
        if lk is None:
            lk = threading.Lock()
            _locks[project_id] = lk
        return lk


# ── Naming ──────────────────────────────────────────────────────────────────

def worktree_root(project: dict) -> Path | None:
    base = project.get('project_path') or ''
    if not base:
        return None
    return Path(base) / '.clayrune' / 'agents'


def worktree_path(project: dict, session_id: str) -> Path | None:
    root = worktree_root(project)
    if root is None or not _SAFE_ID.match(session_id or ''):
        return None
    return root / session_id


def branch_name(session_id: str) -> str:
    return f'clayrune/agent/{session_id}'


def branch_exists(project: dict, session_id: str) -> bool:
    """True when the session's agent branch is in the project repository."""
    base = project.get('project_path') or ''
    if not base or not _SAFE_ID.match(session_id or '') or not (Path(base) / '.git').exists():
        return False
    ok, refs = _sync.git_run(base, ['branch', '--list', branch_name(session_id)])
    return ok and refs.strip() != ''


def is_hivemind_worker(session_id: str) -> bool:
    """Hivemind workers mint `hm_<8 hex>` session ids; dispatched agents mint
    bare 12-hex ids, so the prefix cannot collide. A hivemind worker's branch
    lands via its hivemind's integration branch, never via merge_back()."""
    return (session_id or '').startswith('hm_')


_LOC_BASELINE_FILE = 'clayrune-loc-base-commit'


def _capture_loc_baseline(wts: str) -> None:
    """Freeze the commit this worktree's branch actually started at, into the
    worktree's admin git-dir (NOT the working tree, so it never shows up as
    an untracked file in the agent's own diff).

    `merge-base(HEAD, base_ref)`, recomputed later, is not durable: once the
    agent's own commits land on base_ref (e.g. the project's standing
    "always commit + merge/land your work" instruction), base_ref advances
    to include HEAD and the merge-base collapses to HEAD itself, zeroing out
    the LOC diff (MC-998 review finding #5). This file is written once, at
    creation, while HEAD is still exactly the starting point, and is read
    back verbatim regardless of what base_ref does afterward.
    """
    ok, head = _sync.git_run(wts, ['rev-parse', 'HEAD'], timeout=10)
    if not ok or not head.strip():
        return
    ok, gitdir = _sync.git_run(wts, ['rev-parse', '--absolute-git-dir'], timeout=10)
    if not ok or not gitdir.strip():
        return
    try:
        (Path(gitdir.strip()) / _LOC_BASELINE_FILE).write_text(head.strip(), encoding='utf-8')
    except OSError as e:
        _plog(f"[worktree] could not persist LOC baseline: {e}")


def loc_baseline_commit(wts: str) -> str:
    """Read back the baseline `_capture_loc_baseline` wrote, or '' if this
    worktree predates the fix (caller should fall back to merge-base)."""
    ok, gitdir = _sync.git_run(wts, ['rev-parse', '--absolute-git-dir'], timeout=10)
    if not ok or not gitdir.strip():
        return ''
    try:
        return (Path(gitdir.strip()) / _LOC_BASELINE_FILE).read_text(encoding='utf-8').strip()
    except OSError:
        return ''


# ── Linking shared runtime dirs (requirement #1) ────────────────────────────

def _link_dir(link: Path, target: Path) -> bool:
    """Create a directory junction (Windows) or symlink (POSIX). Junctions are
    used on Windows deliberately: unlike symlinks they need no admin rights and
    no Developer Mode."""
    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            return True
        if link.exists():
            # A TRACKED placeholder dir (e.g. data/projects shipping a single
            # .gitkeep) arrives from the checkout and would otherwise make us
            # skip the junction — leaving the agent with an empty data dir that
            # merely LOOKS present. Replace it only when it holds nothing but
            # placeholders; never clobber real content.
            try:
                entries = [e.name for e in link.iterdir()]
            except Exception:
                return True
            if entries and not set(entries) <= _PLACEHOLDERS:
                return True  # real content — leave it, don't destroy anything
            shutil.rmtree(str(link), ignore_errors=True)
            if link.exists():
                return True
        if _IS_WINDOWS:
            r = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                               capture_output=True, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace',
                               creationflags=_sync._POPEN_FLAGS,
                               startupinfo=_sync._STARTUPINFO)
            return r.returncode == 0
        os.symlink(str(target), str(link), target_is_directory=True)
        return True
    except Exception as e:
        _plog(f"[worktree] link {link.name} failed: {e}")
        return False


def _link_file(link: Path, target: Path) -> bool:
    """Files (config.json, settings.json) are COPIED, not linked — an agent
    writing config in its worktree must not mutate the live install's config."""
    try:
        if link.exists():
            return True
        link.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(target), str(link))
        return True
    except Exception as e:
        _plog(f"[worktree] copy {link.name} failed: {e}")
        return False


def _shared_runtime(project: dict) -> tuple[str, ...]:
    custom = project.get('worktree_shared_runtime')
    if isinstance(custom, (list, tuple)) and custom:
        return tuple(str(c) for c in custom)
    return DEFAULT_SHARED_RUNTIME


def link_runtime(project: dict, wt: Path) -> list[str]:
    """Link/copy the gitignored-but-needed runtime paths into a worktree.
    Returns the list of entries actually materialized."""
    base = Path(project.get('project_path') or '')
    done = []
    for rel in _shared_runtime(project):
        target = base / rel
        if not target.exists():
            continue
        link = wt / rel
        ok = _link_file(link, target) if target.is_file() else _link_dir(link, target)
        if ok:
            done.append(rel)
    return done


def unlink_runtime(project: dict, wt: Path) -> None:
    """Remove junctions/symlinks BEFORE deleting a worktree.

    LOAD-BEARING: a recursive delete that follows a junction would delete the
    REAL .venv / data/projects behind it. Always call this first — `git
    worktree remove` and any rmtree must never walk into a link.
    """
    for rel in _shared_runtime(project):
        link = wt / rel
        try:
            if not (link.exists() or link.is_symlink()):
                continue
            if link.is_dir() and not link.is_symlink() and _IS_WINDOWS:
                # Windows junction: rmdir unlinks without touching the target.
                subprocess.run(['cmd', '/c', 'rmdir', str(link)],
                               capture_output=True, stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace',
                               creationflags=_sync._POPEN_FLAGS,
                               startupinfo=_sync._STARTUPINFO)
            elif link.is_symlink():
                link.unlink()
            elif link.is_file():
                link.unlink()
        except Exception as e:
            _plog(f"[worktree] unlink {rel} failed: {e}")


def _is_junction(path) -> bool:
    """Windows directory junction (mount-point reparse point). Hand-rolled
    because `os.path.isjunction` only exists on Python 3.12+ and installs run
    3.11. Always False off Windows."""
    if not _IS_WINDOWS:
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (bool(getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            and getattr(st, 'st_reparse_tag', 0) == stat.IO_REPARSE_TAG_MOUNT_POINT)


def _is_link(path) -> bool:
    """True for a symlink OR a Windows directory junction, without following
    it. `Path.is_symlink()` is False for a junction, so check both."""
    try:
        return os.path.islink(path) or _is_junction(path)
    except OSError:
        return False


def _unlink_link(path: str) -> None:
    """Remove a link/junction itself, never its target. `os.rmdir` on a junction
    or directory symlink unlinks the reparse point (it refuses a real non-empty
    dir); `os.unlink` covers file symlinks and POSIX dir symlinks."""
    if _is_junction(path):
        os.rmdir(path)
        return
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)


def sever_links(wt: Path) -> tuple[bool, list[str]]:
    """Unlink EVERY junction/symlink under a worktree, not just the ones in
    `_shared_runtime`. Walks with `os.scandir` and never descends into a link.

    Agents make their own links (CLAUDE.md tells them to junction the main
    checkout's tools/smoke/node_modules in to run smokes), and
    `git worktree remove --force` walks straight through such a junction and
    empties the target (main checkout's node_modules wiped 2026-10-01, twice).

    Returns (ok, severed). ok is False if a link could not be removed or a
    directory could not be listed — the caller must then NOT delete the tree,
    because an unverified walk cannot rule out a live link.
    """
    root = str(wt)
    severed: list[str] = []
    if _is_link(root):
        _plog(f"[worktree] teardown refused: worktree root {root} is itself a link")
        return False, severed
    ok = True
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError as e:
            _plog(f"[worktree] cannot scan {cur} for links: {e}")
            ok = False
            continue
        for e in entries:
            if _is_link(e.path):
                try:
                    _unlink_link(e.path)
                    severed.append(e.path)
                    _plog(f"[worktree] severed link {e.path}")
                except OSError as ex:
                    _plog(f"[worktree] could not sever link {e.path}: {ex}")
                    ok = False
                    continue
                if os.path.lexists(e.path):
                    _plog(f"[worktree] link {e.path} still present after unlink")
                    ok = False
            elif e.is_dir(follow_symlinks=False):
                stack.append(e.path)
    return ok, severed


def prepare_delete(project: dict, wt: Path) -> bool:
    """Make a worktree safe to delete: unlink the known shared-runtime links,
    then sever every other link found by walking the tree. False means a link
    survived or could not be ruled out — the caller must refuse to delete and
    never fall through to a recursive delete."""
    unlink_runtime(project, wt)
    ok, _ = sever_links(wt)
    return ok


# ── Rewriting .mcp.json (requirement #2) ────────────────────────────────────

def retarget_mcp(project: dict, wt: Path) -> bool:
    """Rewrite absolute main-tree paths in the worktree's .mcp.json so MCP
    servers (notably filesystem) operate on the WORKTREE, not the main tree.

    Without this the agent edits the worktree through Edit/Bash but reads and
    writes the main tree through MCP — a split brain worse than the original
    clobbering bug.
    """
    p = wt / '.mcp.json'
    if not p.exists():
        return True  # nothing to retarget
    base = str(Path(project.get('project_path') or '')).replace('\\', '/')
    if not base:
        return False
    try:
        raw = p.read_text(encoding='utf-8')
        wt_s = str(wt).replace('\\', '/')
        # Match both slash conventions the file might use.
        out = raw.replace(base, wt_s).replace(base.replace('/', '\\\\'),
                                              wt_s.replace('/', '\\\\'))
        if out != raw:
            p.write_text(out, encoding='utf-8')
        return True
    except Exception as e:
        _plog(f"[worktree] mcp retarget failed: {e}")
        return False


# ── Lifecycle ───────────────────────────────────────────────────────────────

def _same_dir(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


def valid_worktree(base: str, wt) -> tuple[bool, str]:
    """(ok, why) -- is `wt` a live linked worktree of the repository at `base`?

    A directory holding a `.git` marker file is not enough: after `git worktree
    remove` (or a prune) a restored directory keeps its old `gitdir:` pointer
    to registration that no longer exists, and every git command inside it
    fails. Ask git itself: the tree must be its own toplevel (not a subfolder
    of some enclosing repo) and share the common git dir of `base`."""
    wt = str(wt)
    ok, out = _sync.git_run(wt, ['rev-parse', '--show-toplevel', '--git-common-dir'], timeout=15)
    if not ok:
        return False, f'git rejects {wt}: {out}'
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False, f'unexpected git answer for {wt}: {out!r}'
    top, common = lines[0], lines[1]
    ok, bout = _sync.git_run(base, ['rev-parse', '--git-common-dir'], timeout=15)
    if not ok:
        return False, f'git rejects {base}: {bout}'
    base_common = bout.strip()
    if not os.path.isabs(common):
        common = os.path.join(wt, common)
    if not os.path.isabs(base_common):
        base_common = os.path.join(base, base_common)
    if not _same_dir(top, wt):
        return False, f'{wt} is inside the repository at {top}, not a worktree of its own'
    if not _same_dir(common, base_common):
        return False, f'{wt} belongs to {common}, not the project repository {base_common}'
    return True, ''


def create(project: dict, session_id: str, base_ref: str = 'HEAD', *, isolated: bool = False):
    """Create an isolated worktree for one agent session.

    Returns (ok, path_or_error). Best-effort: on ANY failure the caller should
    fall back to the shared project_path (today's behavior) rather than fail
    the dispatch.
    """
    pid = project.get('id', '')
    base = project.get('project_path') or ''
    if not _sync.is_git_repo(base):
        return False, 'not a git repository'
    wt = worktree_path(project, session_id)
    if wt is None:
        return False, 'bad session id or project_path'

    with _lock(pid):
        if wt.exists() and (wt / '.git').exists():
            good, why = valid_worktree(base, wt)
            return (True, str(wt)) if good else (False, f'{wt} is not a usable worktree: {why}')
        if wt.exists():
            return False, f'{wt} exists but is not a worktree'
        wt.parent.mkdir(parents=True, exist_ok=True)
        branch = branch_name(session_id)
        # Reuse the branch if a prior run left it behind.
        ok, refs = _sync.git_run(base, ['branch', '--list', branch])
        have = ok and refs.strip() != ''
        args = (['worktree', 'add', str(wt), branch] if have
                else ['worktree', 'add', '-b', branch, str(wt), base_ref])
        ok, msg = _sync.git_run(base, args, timeout=120)
        if not ok:
            return False, f'git worktree add failed: {msg}'
        if not have:
            _capture_loc_baseline(str(wt))

        # Frozen verification must never inherit live data/config/venv links.
        linked = [] if isolated else link_runtime(project, wt)
        if not isolated:
            retarget_mcp(project, wt)
            _sync._ensure_gitignore_entry(base, '.clayrune/')
        _plog(f"[worktree] created {wt.name} on {branch} (linked: {', '.join(linked) or 'none'})")
        if _log_activity:
            _log_activity(pid, f'Agent worktree created: {session_id[:8]} on {branch}')
        return True, str(wt)


def has_unmerged_work(project: dict, session_id: str, target_ref: str = '') -> bool:
    """True when this worktree holds work that would be DESTROYED by a delete:
    uncommitted changes (including ignored output outside runtime/caches), or
    commits not reachable from target_ref. `_scratch` is archived on removal.

    Guards the teardown paths. Losing an agent's work to an automatic cleanup
    would be the same class of silent data loss this whole feature exists to
    prevent — only worse, because we'd be the ones causing it.
    """
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return False
    wts = str(wt)
    try:
        if _holds_uncommitted_work(project, wt):
            return True
        ref = target_ref or _base_ref(project)
        ok, _ = _sync.git_run(wts, ['rev-parse', '--verify', ref], timeout=10)
        if not ok:
            return True  # can't prove it's merged → assume it isn't (fail safe)
        ahead, _behind = _sync._ahead_behind(wts, 'HEAD', ref)
        return ahead > 0
    except Exception as e:
        _plog(f"[worktree] cannot prove {session_id[:12]} safe to remove: {e}")
        return True  # fail closed


def _holds_uncommitted_work(project: dict, wt: Path) -> bool:
    """Uncommitted changes, or ignored output `git status` does not show.
    Raises when the ignored files cannot be inspected."""
    return (dirty_outside_runtime(project, wt, linked_only=True)
            or has_ignored_work(wt, _shared_runtime(project), is_link=_is_link))


def _base_ref(project: dict) -> str:
    """The branch an agent's work merges back into."""
    b = (project.get('worktree_base_branch')
         or project.get('code_sync_branch') or 'master').strip() or 'master'
    return 'master' if b.startswith('-') else b


def merge_back(project: dict, session_id: str, target_ref: str = ''):
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return 'nothing', 'no worktree'
    from mc.dev_harness_landing import merge_back as managed_landing
    return managed_landing(project, session_id, target_ref, _merge_back_locked)


def _merge_back_locked(project: dict, session_id: str, target_ref: str, owner):
    """Merge one agent's committed work back into the project's base branch.

    Without this an agent's commits sit stranded on clayrune/agent/<sid> and
    never reach the user's tree — isolation would silently become work loss.

    Returns (status, detail):
      'nothing'  — no commits to merge
      'dirty'    — uncommitted changes; nothing merged, worktree preserved
      'clean'    — merged into the base branch
      'conflict' — overlapping edits; merge ABORTED, branch preserved for the
                   human. Never auto-resolved.
      'skipped'  — base tree busy/unmergeable (or a hivemind worker); branch
                   preserved
      'awaiting_review' — the project's merge_requires_review gate is on and
                   the branch tip has no `pass` review on record (MC-1075);
                   nothing merged, branch and worktree preserved. A review of
                   an older SHA does not count.
      'blocked' — configured verification found new failures or could not
                   complete. Detail is a dict containing landing_gate; configured
                   clean/conflict results also carry that projection.
    """
    base = project.get('project_path') or ''
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return 'nothing', 'no worktree'
    # A hivemind worker's commits go to hivemind/<id> (integration branch), one
    # workstream at a time behind a smoke gate — never straight into the base
    # branch from session end or the stale-worktree gc. An explicit target_ref
    # is the integration path's own call and is honoured.
    if is_hivemind_worker(session_id) and not target_ref:
        return 'skipped', 'hivemind worker: lands via its hivemind integration branch'
    wts = str(wt)
    ref = target_ref or _base_ref(project)
    if dirty_outside_runtime(project, wt, linked_only=True):
        return 'dirty', 'uncommitted changes in agent worktree'
    ok, _ = _sync.git_run(wts, ['rev-parse', '--verify', ref], timeout=10)
    if not ok:
        return 'skipped', f'unknown base ref {ref}'
    ahead, _ = _sync._ahead_behind(wts, 'HEAD', ref)
    if ahead <= 0:
        return 'nothing', 'no new commits'
    branch = branch_name(session_id)
    from mc.dev_harness_landing import prepare
    candidate = prepare(project, owner, branch)
    merge_ref = candidate.tip
    # Review gate (MC-1075): only for a landing on the project's base branch.
    # An explicit target_ref is the integration path's own call (see above).
    if _cold_gate.gated(project) and ref == _base_ref(project):
        tip = candidate.tip
        held = _cold_gate.hold_reason(project, branch, tip)
        if held:
            _plog(f"[worktree] {branch} HELD for review: {held}")
            return 'awaiting_review', held
        # Merge the exact commit that was reviewed, not whatever the branch
        # name points at a moment later.
        merge_ref = tip
    # Merge happens in the MAIN tree, so it must be clean — never fight the
    # user's own uncommitted edits.
    from mc.dev_harness_integration_inputs import tracked_dirty
    if tracked_dirty(Path(base)):
        return 'skipped', 'main working tree is dirty'
    cur = _sync.git_run(base, ['rev-parse', '--abbrev-ref', 'HEAD'])[1].strip()
    if cur != ref:
        return 'skipped', f'main tree is on {cur}, not {ref}'
    from mc.landing_gate import verify
    verification = verify(project, wt, ref, branch, owner)
    if verification is not None:
        _plog('[worktree] landing verification: ' + json.dumps(verification, ensure_ascii=True))
        if verification['status'] == 'blocked':
            return 'blocked', {'landing_gate': verification}
        # Commands can take minutes. Revalidate both pins, source and standards
        # after restoring the borrowed agent checkout and before moving target.
        candidate.revalidate()
    args = ['merge', '--no-edit', merge_ref]
    if merge_ref != branch:
        args[2:2] = ['-m', f"Merge branch '{branch}' (reviewed {merge_ref[:8]})"]
    with candidate.git_environment() as env:
        if _cold_gate.gated(project) and ref == _base_ref(project):
            held = _cold_gate.hold_reason(project, branch, candidate.tip)
            if held:
                return 'awaiting_review', held
        ok, msg = _sync.git_run(base, args, timeout=120, env=env)
    if ok:
        candidate.verify_landed()
        _plog(f"[worktree] merged {branch} into {ref}")
        if _log_activity:
            _log_activity(project.get('id', ''),
                          f'Agent worktree merged back: {session_id[:8]} → {ref}')
        return 'clean', ({'message': msg, 'landing_gate': verification}
                         if verification is not None else msg)
    _sync.git_run(base, ['merge', '--abort'], timeout=30)
    _plog(f"[worktree] CONFLICT merging {branch} into {ref} — branch preserved")
    if _log_activity:
        _log_activity(project.get('id', ''),
                      f'Agent worktree CONFLICT: {session_id[:8]} — '
                      f'branch {branch} preserved for manual merge')
    return 'conflict', ({'message': msg, 'landing_gate': verification}
                        if verification is not None else msg)


# ── Teardown guards (MC-1029) ───────────────────────────────────────────────
#
# Incident 2026-10-01: a registered background script ran from a worktree's
# `_scratch/`; the session ended, `remove()` deleted the worktree, and the
# script plus every output vanished while the process kept waiting. Two
# separate holes: (1) a LIVE process still depended on the tree; (2) gitignored
# work (`_scratch/`) is invisible to `has_unmerged_work` (`git status` skips
# ignored files), so a "clean" worktree can still hold the agent's only copy.

SCRATCH_DIR = '_scratch'


def _norm_path(p: str) -> str:
    return os.path.normpath(p).replace('\\', '/').lower()


def _command_lines(pids: list[int]) -> dict[int, str]:
    """Full command line per live PID without psutil (which is not a declared
    dependency): /proc on Linux, one PowerShell CIM query on Windows. Absent
    PIDs are simply missing from the result. Never raises. The registry keeps
    only an 80-char preview — shorter than a worktree path — so this is the
    only way to see `python C:\\...\\_scratch\\x.py` in full."""
    out: dict[int, str] = {}
    if not pids:
        return out
    try:
        if _IS_WINDOWS:
            filt = ' or '.join(f'ProcessId={int(p)}' for p in pids)
            script = (f"Get-CimInstance Win32_Process -Filter '{filt}' | "
                      "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
            r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                               capture_output=True, stdin=subprocess.DEVNULL, text=True,
                               encoding='utf-8', errors='replace', timeout=20,
                               creationflags=_sync._POPEN_FLAGS, startupinfo=_sync._STARTUPINFO)
            for line in r.stdout.splitlines():
                pid_s, _, cmd = line.partition('\t')
                if pid_s.strip().isdigit():
                    out[int(pid_s)] = cmd
        else:
            for p in pids:
                try:
                    raw = Path(f'/proc/{int(p)}/cmdline').read_bytes()
                    out[int(p)] = raw.replace(b'\0', b' ').decode('utf-8', 'replace')
                except OSError:
                    pass
    except Exception as e:
        _plog(f"[worktree] command-line lookup failed: {e}")
    return out


def live_process_refs(project: dict, session_id: str) -> list[dict]:
    """Registered, still-running processes that depend on this worktree.

    A registry entry counts when its recorded command mentions the worktree
    path, or when the live process's full command line does (psutil also
    checks its cwd when installed). The session's own agent/housekeeping
    process is excluded: it always runs in its worktree and is not "work that
    outlives the session". Known gap: with no psutil, a process that merely
    has the worktree as its cwd (`python x.py` run from inside it) and a short
    preview is not seen — Windows exposes no stdlib cwd lookup.
    Returns [] when no registry source is wired. Never raises.
    """
    wt = worktree_path(project, session_id)
    if wt is None or _live_processes is None:
        return []
    try:
        entries = list(_live_processes())
    except Exception as e:
        _plog(f"[worktree] process registry snapshot failed: {e}")
        return []
    needle = re.compile(re.escape(_norm_path(str(wt))) + r'(?![A-Za-z0-9_-])')
    try:
        import psutil  # optional; same policy as the guardian's hung-vs-thinking probe
    except ImportError:
        psutil = None
    # Other sessions' agent CLIs run in their own trees, never this one; only
    # scripts/jobs/terminals are plausible dependents, and skipping the rest
    # keeps the no-psutil command-line lookup to a handful of PIDs.
    candidates = [e for e in entries if not (
        e.get('type') in ('agent', 'housekeeping'))]
    hits = []
    unmatched = []
    for e in candidates:
        try:
            if needle.search(_norm_path(e.get('command_preview') or '')):
                hits.append(e)
            else:
                unmatched.append(e)
        except Exception as ex:
            _plog(f"[worktree] process ref check failed for entry {e.get('pid')}: {ex}")
    if psutil is None:
        cmds = _command_lines([e['pid'] for e in unmatched if isinstance(e.get('pid'), int)])
    else:
        cmds = {}
    for e in unmatched:
        try:
            pid = e.get('pid')
            texts = [cmds[pid]] if pid in cmds else []
            if psutil is not None and isinstance(pid, int):
                try:
                    pr = psutil.Process(pid)
                    texts.append(pr.cwd())
                    texts.extend(pr.cmdline())
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    pass
            if any(needle.search(_norm_path(t)) for t in texts if t):
                hits.append(e)
        except Exception as ex:
            _plog(f"[worktree] process ref check failed for entry {e.get('pid')}: {ex}")
    return hits


def _scratch_walk(scratch: Path) -> tuple[list[Path], list[str]]:
    """Regular files under `scratch` (relative paths) plus links skipped. Never
    descends into or copies through a link — same rule as `sever_links`: a
    walk that follows a junction would copy (and later delete) the target."""
    files: list[Path] = []
    links: list[str] = []
    stack = [scratch]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for e in it:
                if _is_link(e.path):
                    links.append(e.path)
                elif e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    files.append(Path(e.path).relative_to(scratch))
    return files, links


def archive_scratch(wt: Path, session_id: str) -> tuple[bool, str, int]:
    """Copy `<wt>/_scratch` to `<data>/data/agent_scratch/<session_id>/` (outside
    every worktree and gitignored) so the tree can be deleted without losing it.

    Returns (ok, dest_or_error, n_files). (True, '', 0) when there is nothing to
    archive. ok=False means the copy could not be verified — the caller must
    keep the worktree. Copies are size-verified before returning ok.
    """
    scratch = wt / SCRATCH_DIR
    if _is_link(str(scratch)) or not scratch.is_dir():
        return True, '', 0
    try:
        files, links = _scratch_walk(scratch)
        if not files:
            return True, '', 0
        if _sync._data_root is None:
            return False, 'no data root configured for the scratch archive', len(files)
        root = Path(_sync._data_root) / 'data' / 'agent_scratch'
        dest = root / session_id
        n = 2
        while dest.exists():
            dest = root / f'{session_id}-{n}'
            n += 1
        for rel in files:
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(scratch / rel), str(out))
            if out.stat().st_size != (scratch / rel).stat().st_size:
                return False, f'size mismatch copying {rel} to {dest}', len(files)
        if links:
            _plog(f"[worktree] scratch archive for {session_id[:12]} skipped "
                  f"{len(links)} link(s): {', '.join(links[:3])}")
        return True, str(dest), len(files)
    except Exception as e:
        return False, f'scratch archive failed: {e}', 0


def remove(project: dict, session_id: str, delete_branch: bool = False,
           force: bool = False):
    from mc.landing_serialization import LandingBusy, landing
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return True, 'nothing to remove'
    if force:
        return _remove_locked(project, session_id, delete_branch, force)
    try:
        with landing(Path(project['project_path'])):
            return _remove_locked(project, session_id, delete_branch, force)
    except LandingBusy:
        return False, 'deferred: repository landing is busy'


def _remove_locked(project: dict, session_id: str, delete_branch: bool,
           force: bool = False):
    """Tear down an agent worktree. Unlinks runtime junctions FIRST so the
    delete can never follow one into the real .venv / data/projects.

    REFUSES to delete a worktree holding unmerged/uncommitted work unless
    force=True — an automatic cleanup must never destroy an agent's output.
    """
    pid = project.get('id', '')
    base = project.get('project_path') or ''
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return True, 'nothing to remove'
    from mc.dev_harness_landing import held
    if not force and held(project, branch_name(session_id)):
        return False, 'refused: awaiting native standards review'
    if not force and has_unmerged_work(project, session_id):
        return False, 'refused: worktree has unmerged or uncommitted work'
    if not force:
        refs = live_process_refs(project, session_id)
        if refs:
            pids = ', '.join(str(r.get('pid')) for r in refs[:5])
            _plog(f"[worktree] remove {session_id[:12]} deferred: {len(refs)} "
                  f"registered process(es) still reference the worktree (pid {pids})")
            return False, (f'deferred: {len(refs)} registered process(es) still use '
                           f'the worktree (pid {pids})')
    with _lock(pid):
        # Gitignored `_scratch/` is invisible to has_unmerged_work; archive it
        # outside the tree first. Failure keeps the worktree (force overrides).
        ok, dest, n_scratch = archive_scratch(wt, session_id)
        if not ok and not force:
            _plog(f"[worktree] remove {session_id[:12]} refused: {dest}")
            return False, f'refused: could not archive {SCRATCH_DIR}: {dest}'
        if n_scratch and ok:
            _plog(f"[worktree] archived {n_scratch} {SCRATCH_DIR} file(s) of "
                  f"{session_id[:12]} to {dest}")
            if _log_activity:
                _log_activity(pid, f'Agent worktree {session_id[:8]}: {n_scratch} '
                                   f'{SCRATCH_DIR} file(s) archived to {dest}')
        if not prepare_delete(project, wt):  # MUST precede any delete
            _plog(f"[worktree] remove {session_id[:12]} refused: a link under "
                  f"the worktree could not be severed")
            return False, 'refused: a junction/symlink in the worktree could not be unlinked'
        ok, msg = _sync.git_run(base, ['worktree', 'remove', '--force', str(wt)],
                                timeout=60)
        if not ok:
            # Fall back to a manual delete, but only after unlinking above.
            try:
                if wt.exists():
                    shutil.rmtree(str(wt))
                _sync.git_run(base, ['worktree', 'prune'])
            except Exception as e:
                return False, f'remove failed: {e} / {msg}'
        if delete_branch:
            _sync.git_run(base, ['branch', '-D', branch_name(session_id)])
        _plog(f"[worktree] removed {session_id[:12]}")
        return True, 'removed'


def list_worktrees(project: dict) -> list[str]:
    """Session ids that currently have a worktree on disk."""
    root = worktree_root(project)
    if root is None or not root.exists():
        return []
    return [d.name for d in root.iterdir() if d.is_dir()]


def _gc_cache_path(project: dict) -> Path | None:
    root = worktree_root(project)
    return None if root is None else root / '_gc_cache.json'


def _load_gc_cache(project: dict) -> dict:
    p = _gc_cache_path(project)
    if p is None or not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception as e:
        _plog(f"[worktree] gc cache read failed for {p}: {e}")
        return {}


def _save_gc_cache(project: dict, cache: dict) -> None:
    p = _gc_cache_path(project)
    if p is None:
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        from mc.atomic_json import write_json_atomic
        write_json_atomic(p, cache)
    except Exception as e:
        _plog(f"[worktree] gc cache write failed for {p}: {e}")


def _fingerprint(project: dict, wt: Path) -> list | None:
    """Cheap snapshot of a worktree's mergeability: HEAD sha +
    dirty flag, where ignored output counts as dirty so that moving the last
    journal out permits a later cleanup.
    Only a still-dirty worktree may be preserved from cache.
    A clean worktree can become mergeable as the base or main checkout changes.
    Measured
    2026-09-25 against the real 269-worktree registry: 9.12s for this cheap
    check vs 23.19s for the full merge_back+remove sequence on every one."""
    wts = str(wt)
    ok, head = _sync.git_run(wts, ['rev-parse', 'HEAD'], timeout=10)
    if not ok:
        return None
    try:
        return [head.strip(), _holds_uncommitted_work(project, wt)]
    except Exception as e:
        _plog(f"[worktree] cannot fingerprint ignored work in {wt.name}: {e}")
        return None


def gc_stale(project: dict, live_session_ids, merge_first: bool = True,
             only_session_ids: Iterable[str] | None = None,
             is_live: Callable[[str], bool] | None = None,
             use_cache: bool = False) -> dict:
    """Reap worktrees whose session is no longer live — a hard kill or an MC
    crash otherwise leaks them forever (the same failure class as the
    watermark-GC gap that truncated the memory index).

    NEVER removes a live session's tree, and never destroys work: each orphan
    is merged back first, and anything still holding unmerged/uncommitted work
    is PRESERVED for the human rather than deleted.

    ``only_session_ids``, when given, restricts the pass to that allowlist —
    used by the startup background gc to touch only the ids that existed in
    its pre-serving snapshot, never a worktree created for a session
    dispatched after boot. ``is_live``, when given, is re-checked immediately
    before each id is touched (on top of the static ``live_session_ids`` set),
    so a snapshot-listed id that got resumed by a live session before gc
    reached it is still skipped. ``use_cache`` consults/updates a per-project
    fingerprint cache (see ``_fingerprint``) to skip the merge_back + remove
    subprocess sequence for previously-preserved worktrees whose HEAD/dirty
    state hasn't changed — conservative by construction: a stale/matching
    cache entry only ever means "preserve one more pass" (same verdict as
    last time), never a skipped delete.

    Returns {'removed': n, 'merged': n, 'preserved': [session_ids]}.
    """
    live = set(live_session_ids or ())
    ids = list_worktrees(project)
    existing_ids = set(ids)
    if only_session_ids is not None:
        allowed = set(only_session_ids)
        ids = [sid for sid in ids if sid in allowed]
    out = {'removed': 0, 'merged': 0, 'preserved': []}
    stored = _load_gc_cache(project) if use_cache else {}
    cache = {sid: fp for sid, fp in stored.items()
             if isinstance(fp, list) and len(fp) == 2 and fp[1] is True
             and sid in existing_ids}
    cache_dirty = cache != stored
    for sid in ids:
        if sid in live:
            continue
        if is_live is not None and is_live(sid):
            continue
        if use_cache and sid in cache:
            wt = worktree_path(project, sid)
            fp = _fingerprint(project, wt) if wt is not None and wt.exists() else None
            if fp is not None and fp == cache[sid]:
                out['preserved'].append(sid)
                continue
            cache.pop(sid)
            cache_dirty = True
        if merge_first:
            status, _ = merge_back(project, sid)
            if status == 'clean':
                out['merged'] += 1
                if use_cache and cache.pop(sid, None) is not None:
                    cache_dirty = True
            elif status in ('awaiting_review', 'awaiting_standards', 'blocked'):
                # Held by the merge review gate: never remove, and never cache
                # the verdict -- a pass recorded later changes it without the
                # worktree's HEAD or dirty flag moving.
                out['preserved'].append(sid)
                _plog(f"[worktree] gc PRESERVED {sid[:12]} — {status}")
                continue
        # remove() refuses (force=False) when work would be lost.
        ok, msg = remove(project, sid, delete_branch=True)
        if ok:
            out['removed'] += 1
            if use_cache and cache.pop(sid, None) is not None:
                cache_dirty = True
        else:
            out['preserved'].append(sid)
            _plog(f"[worktree] gc PRESERVED {sid[:12]} — {msg}")
            if use_cache and msg == 'refused: worktree has unmerged or uncommitted work':
                wt = worktree_path(project, sid)
                fp = _fingerprint(project, wt) if wt is not None and wt.exists() else None
                if fp is not None and fp[1] is True:
                    cache[sid] = fp
                    cache_dirty = True
    if use_cache and cache_dirty:
        _save_gc_cache(project, cache)
    if out['removed'] or out['preserved']:
        _plog(f"[worktree] gc {project.get('id','')}: removed={out['removed']} "
              f"merged={out['merged']} preserved={len(out['preserved'])}")
    return out


# ── Propagation (Phase 3 — turn-gated sync) ─────────────────────────────────

def has_uncommitted(project: dict, session_id: str) -> bool:
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return False
    return _mirror_dirty.dirty_ignoring_mirror(wt, _sync.git_run)


def dirty_outside_runtime(project: dict, wt: Path, *, linked_only: bool = False) -> bool:
    """True when the worktree has uncommitted/untracked work of its OWN.

    The linked runtime paths (`data/projects` is a junction into the main
    checkout) show the MAIN tree's untracked runtime files — e.g. a
    `*_skill_stats_archive.jsonl` — inside every worktree's `git status`, so a
    plain `_sync._dirty` marks every worker dirty. `linked_only` is for the
    worktree gates that protect edits during landing, cleanup and sync. They
    exclude actual links and keep tracked changes except placeholders hidden
    by POSIX symlinks. The survey still classifies configured runtime paths.
    """
    runtime = _shared_runtime(project)
    if linked_only:
        ok, out = _sync.git_run(str(wt), _mirror_dirty.STATUS_ARGS)
        if not ok:
            return False
        remaining = _mirror_dirty.remaining_dirty(wt, out).splitlines()
        if not remaining:
            return False
        base = Path(project.get('project_path') or '')
        runtime = tuple(rel for rel in runtime
                        if _is_link(wt / rel) and (wt / rel).resolve() == (base / rel).resolve())
        if not runtime:
            return True
        hidden_placeholders = {f'{rel}/{name}' for rel in runtime if (wt / rel).is_symlink()
                               for name in _PLACEHOLDERS}
        for line in remaining:
            if line.startswith('? '):
                continue
            if line.startswith('1 .D ') and line.split(' ', 8)[-1] in hidden_placeholders:
                continue
            return True
    specs = [f':(exclude,literal){rel}' for rel in runtime]
    ok, out = _sync.git_run(str(wt), [*_mirror_dirty.STATUS_ARGS, '--', '.', *specs])
    if not ok:
        return linked_only  # if the unfiltered check found changes, keep the gate closed
    return bool(_mirror_dirty.remaining_dirty(wt, out).strip())


def sync_into(project: dict, session_id: str, source_ref: str = 'master'):
    """Merge `source_ref` into one agent's worktree — the "awareness becomes
    availability" step.

    Returns (status, detail) where status is one of:
      'skipped'  — nothing to do, or the tree is dirty (agent mid-edit)
      'clean'    — merged, the agent silently gained the sibling's work
      'conflict' — overlapping edits; the merge was ABORTED and the tree left
                   exactly as the agent had it. Escalate; never auto-resolve.

    CALLER CONTRACT: only invoke between an agent's turns, never while its
    session status is 'running'. Merging a tree mid-edit is precisely the
    clobbering this whole feature exists to prevent.
    """
    wt = worktree_path(project, session_id)
    if wt is None or not wt.exists():
        return 'skipped', 'no worktree'
    wts = str(wt)
    if dirty_outside_runtime(project, wt, linked_only=True):
        # Uncommitted work in flight — merging would fight the agent's edits.
        return 'skipped', 'worktree dirty'
    ok, _ = _sync.git_run(wts, ['rev-parse', '--verify', source_ref], timeout=10)
    if not ok:
        return 'skipped', f'unknown ref {source_ref}'
    behind_ahead = _sync._ahead_behind(wts, 'HEAD', source_ref)
    if behind_ahead[1] == 0:
        return 'skipped', 'already up to date'
    ok, msg = _sync.git_run(wts, ['merge', '--no-edit', source_ref], timeout=120)
    if ok:
        return 'clean', msg
    # Conflict (or any merge failure): restore the agent's tree exactly.
    _sync.git_run(wts, ['merge', '--abort'], timeout=30)
    return 'conflict', msg
