"""Land a detached Desk post commit in the site's checked-out branch."""
from __future__ import annotations

import subprocess
from pathlib import Path

from mc.desk_website import WebsiteError


def git(root: Path, *args: str) -> str:
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        raise WebsiteError(result.stderr.strip() or f'Git {args[0]} exited with code {result.returncode}.')
    return result.stdout.strip()


def _checked_out_ref(repo: Path) -> str:
    try:
        return git(repo, 'symbolic-ref', '--quiet', 'HEAD')
    except WebsiteError as error:
        raise WebsiteError('Check out the website source branch in the configured site folder, then continue publishing.') from error


def source(repo: Path) -> tuple[str, str, str | None]:
    if Path(git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo:
        raise WebsiteError('Choose the root folder of the site Git repository.')
    reference = _checked_out_ref(repo)
    head = branch_head(repo, reference)
    remotes = git(repo, 'remote').splitlines()
    if 'origin' in remotes:
        return reference, head, 'origin'
    if len(remotes) > 1:
        raise WebsiteError('The website has multiple remotes. Configure which one is origin, then continue.')
    return reference, head, remotes[0] if remotes else None


def branch_head(repo: Path, reference: str) -> str:
    if _checked_out_ref(repo) != reference:
        raise WebsiteError('The website checkout switched branches. Return it to the source branch, then continue publishing.')
    return git(repo, 'rev-parse', '--verify', reference)


class BranchMoved(WebsiteError):
    def __init__(self, head: str):
        super().__init__('The website source branch advanced. Continue publishing to use its latest commit.')
        self.head = head


def fast_forward(repo: Path, reference: str, base: str, commit: str) -> None:
    latest = branch_head(repo, reference)
    if latest != base:
        raise BranchMoved(latest)
    if commit == base:
        return
    try:
        git(repo, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', commit)
    except WebsiteError as error:
        latest = branch_head(repo, reference)
        if latest != base:
            raise BranchMoved(latest) from error
        raise WebsiteError('Git could not fast-forward the website checkout. Keep your local edits by committing or '
                           f'moving the files that Git lists, then choose Continue publishing. {error}') from error


def rebase(worktree: Path, base: str, latest: str) -> None:
    try:
        git(worktree, 'rebase', '--no-update-refs', '--onto', latest, base)
    except WebsiteError as error:
        raise WebsiteError('The website branch changed and Git could not rebase this post. Review the latest '
                           f'site changes, then choose Continue publishing. {error}') from error
