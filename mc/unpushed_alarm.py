"""Say so when a release branch has sat ahead of its remote for over a day.

Merged but unpushed work reaches nobody else, and nothing shows it. For each
project whose folder is a git checkout: the release branch is its configured
base branch, else ``master``/``main``. Silent when there is no such branch, no
remote-tracking branch for it, or nothing local to push.

Reads only: no fetch, no push. The count is against the remote as this machine
last saw it, which a push from here updates.
"""

from __future__ import annotations

import time
from pathlib import Path

from mc import health_notice
from mc.core import _log

PREFIX = 'unpushed:'
AFTER_S = 86400


class UnpushedAlarm:
    def __init__(self, *, load_projects, git):
        """``git(repo, args) -> (ok, output)`` (mc.project_sync.git_run)."""
        self._load_projects = load_projects
        self._git = git

    def _run(self, repo, *args) -> str:
        ok, out = self._git(repo, list(args))
        if not ok:
            raise RuntimeError(out)
        return out

    def _branch(self, repo, project) -> str:
        configured = str(project.get('worktree_base_branch')
                         or project.get('code_sync_branch') or '').strip()
        for name in ([configured] if configured else ['master', 'main']):
            ok, _ = self._git(repo, ['rev-parse', '--verify', '--quiet',
                                     f'refs/heads/{name}'])
            if ok:
                return name
        return ''

    def _upstream(self, repo, branch) -> str:
        """Full remote-tracking ref for ``branch``, or ''."""
        ok, ref = self._git(repo, ['rev-parse', '--symbolic-full-name',
                                   f'{branch}@{{upstream}}'])
        if ok and ref.startswith('refs/remotes/'):
            return ref
        ref = f'refs/remotes/origin/{branch}'
        ok, _ = self._git(repo, ['rev-parse', '--verify', '--quiet', ref])
        return ref if ok else ''

    def _since(self, repo, branch, upstream, unpushed: set) -> float:
        """When the branch became ahead: the oldest of the unbroken run of
        unpushed tips in its reflog. Commit dates are only the fallback, since
        a fast-forward brings in commits written long before they landed."""
        since = 0.0
        ok, out = self._git(repo, ['log', '-g', '--date=unix', '--format=%H %gd',
                                   f'refs/heads/{branch}', '--'])
        for line in (out.splitlines() if ok else []):
            sha, _, selector = line.partition(' ')
            if sha not in unpushed:
                break
            since = float(selector.rpartition('@{')[2].rstrip('}'))
        if since:
            return since
        dates = self._run(repo, 'log', '--first-parent', '--format=%ct',
                          f'{upstream}..refs/heads/{branch}', '--').split()
        return float(min(dates, key=int))

    def inspect(self, project) -> tuple | None:
        """(count, since_epoch, branch, upstream) when ahead, else None.
        Raises when git cannot answer."""
        repo = str(project.get('project_path') or '')
        branch = self._branch(repo, project)
        upstream = self._upstream(repo, branch) if branch else ''
        if not upstream:
            return None
        unpushed = set(self._run(repo, 'rev-list',
                                 f'{upstream}..refs/heads/{branch}', '--').split())
        if not unpushed:
            return None
        return (len(unpushed), self._since(repo, branch, upstream, unpushed),
                branch, upstream[len('refs/remotes/'):])

    def check(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        repos: dict = {}
        for project in sorted(self._load_projects(), key=lambda p: str(p.get('id'))):
            path = str(project.get('project_path') or '')
            if path and (Path(path) / '.git').exists():
                repos.setdefault(Path(path).resolve(), project)

        live = set()
        for project in repos.values():
            pid = str(project.get('id'))
            key = PREFIX + pid
            live.add(key)
            try:
                found = self.inspect(project)
            except Exception as e:
                _log(f'[health] unpushed check failed for {pid}: {e}')
                continue     # unknown: leave whatever is up
            if not found or now - found[1] < AFTER_S:
                health_notice.clear(key)
                continue
            count, _since, branch, upstream = found
            health_notice.raise_notice(
                key, 'Commits not pushed',
                f'{project.get("name") or pid}: {branch} has been ahead of {upstream} for '
                f'over a day, by {count} commit{"" if count == 1 else "s"}.',
                project_id=pid)
        for key in health_notice.keys(PREFIX):
            if key not in live:
                health_notice.clear(key)
