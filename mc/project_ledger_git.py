"""Read-only Git evidence for project-ledger release and branch status."""
from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any, Iterable

from mc import agent_worktree, project_ledger as ledger, project_sync
from mc.core import _log

_MASTER = 'refs/remotes/origin/master'
_BRANCHES = 'refs/heads/clayrune/agent/'
_SHA = re.compile(r'[0-9a-f]{40}(?:[0-9a-f]{24})?\Z')


def _git(path: str, *args: str) -> tuple[bool, str]:
    return project_sync.git_run(path, list(args), timeout=4)


def _repo(path: str) -> bool:
    return bool(path) and (Path(path) / '.git').exists()


def capture_tip(project: dict[str, Any] | None, session_id: str, code: dict[str, Any]) -> None:
    # Runs ahead of worktree merge-back on the completion path: a ledger
    # failure must never cost the merge or the completion entry.
    try:
        _capture_tip(project, session_id, code)
    except Exception as exc:
        _log(f'[project-ledger] {session_id}: tip capture failed: {exc}', flush=True)


def _capture_tip(project: dict[str, Any] | None, session_id: str, code: dict[str, Any]) -> None:
    if project is None or code.get('status') != 'ok' or not code.get('head_commits'):
        return
    worktree = agent_worktree.worktree_path(project, session_id)
    if worktree is not None and _repo(str(worktree)):
        try:
            branch = agent_worktree.branch_name(session_id)
            ok, sha = _git(str(worktree), 'rev-parse', '--verify', f'refs/heads/{branch}^{{commit}}')
            if ok and _SHA.fullmatch(sha):
                code['ledger_tip'] = sha
        except OSError as exc:
            _log(f'[project-ledger] {session_id}: Git tip unavailable: {exc}', flush=True)


def observe_restart(projects: Iterable[dict[str, Any]]) -> None:
    """Freeze each checkout's HEAD at actual server startup."""
    stamp = time.time()
    for project in projects:
        pid = project.get('id')
        if not isinstance(pid, str) or not pid:
            continue
        repo = str(project.get('project_path') or '')
        sha = ''
        if _repo(repo):
            try:
                ok, sha = _git(repo, 'rev-parse', 'HEAD')
                if not ok:
                    sha = ''
            except OSError as exc:
                _log(f'[project-ledger] {pid}: startup Git snapshot failed: {exc}', flush=True)
        ledger.record(pid, ledger.fact('server_restart_observed', str(stamp), stamp,
                                       head=sha if _SHA.fullmatch(sha) else None))


class GitEvidence:
    def __init__(self, path: str):
        self.path = path
        self.master = ''
        self.branches: dict[str, str] = {}
        self.merged: set[str] = set()
        self.ancestry: dict[tuple[str, str], bool] = {}
        if _repo(path):
            ok, refs = _git(path, 'for-each-ref', '--format=%(refname) %(objectname)', _MASTER, _BRANCHES)
            if not ok:
                raise OSError('Git refs unavailable')
            for line in refs.splitlines():
                ref, _, sha = line.partition(' ')
                if ref == _MASTER:
                    self.master = sha
                elif ref.startswith(_BRANCHES):
                    self.branches[ref[len(_BRANCHES):]] = sha
            if self.master and self.branches:
                ok, merged = _git(path, 'for-each-ref', f'--merged={self.master}',
                                  '--format=%(refname)', _BRANCHES)
                if not ok:
                    raise OSError('Git merged branches unavailable')
                self.merged.update(ref[len(_BRANCHES):] for ref in merged.splitlines())

    def contains(self, ancestor: str, head: str) -> bool:
        if not _SHA.fullmatch(ancestor) or not _SHA.fullmatch(head):
            return False
        key = ancestor, head
        if key not in self.ancestry:
            self.ancestry[key] = _git(self.path, 'merge-base', '--is-ancestor', ancestor, head)[0]
        return self.ancestry[key]

    def landed(self, session_id: str, tip: str) -> bool:
        if session_id in self.branches:
            return session_id in self.merged
        return self.contains(tip, self.master)

    def released(self, boot_head: str) -> tuple[list[tuple[ledger.Fact, bool]], int]:
        if not self.master:
            return [], 0
        has_tag, tag = _git(self.path, 'describe', '--first-parent', '--tags', '--abbrev=0', self.master)
        revision = self.master
        if has_tag:
            ok, base = _git(self.path, 'rev-parse', '--verify', f'refs/tags/{tag}^{{commit}}')
            if not ok or not _SHA.fullmatch(base):
                raise OSError('Git release tag could not be resolved')
            revision = f'{base}..{self.master}'
        ok, number = _git(self.path, 'rev-list', '--first-parent', '--count', revision)
        if not ok:
            raise OSError('Git release commit count unavailable')
        ok, log = _git(self.path, 'log', '--first-parent', f'--max-count={ledger.MAX_ENTRIES}',
                       '--format=%H %cI', revision)
        if not ok:
            raise OSError('Git release history unavailable')
        pending: set[str] = set()
        have_boot = bool(_SHA.fullmatch(boot_head))
        if have_boot:
            ok, unbooted = _git(self.path, 'rev-list', '--first-parent',
                                f'--max-count={ledger.MAX_ENTRIES}', revision, '--not', boot_head)
            if not ok:
                raise OSError('Git startup ancestry unavailable')
            pending.update(unbooted.splitlines())
        values = [(ledger.fact('master_commit', sha, at), have_boot and sha not in pending)
                  for sha, at in (line.split(' ', 1) for line in log.splitlines())]
        return values, int(number) - len(values)
