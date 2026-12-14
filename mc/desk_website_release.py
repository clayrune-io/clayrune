"""Release one human-approved site version from a clean Git worktree."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from mc import desk_website as website
from mc import desk_website_jobs as jobs
from mc.core import _log

# Only read and written under the Desk send lock. An async job keeps its version
# in flight across tick passes. A restarted server treats it as interrupted.
_active: set[tuple[str, str]] = set()


def in_flight(piece_id: str, version_id: str) -> bool:
    return (piece_id, version_id) in _active


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise website.WebsiteError(detail[-1] if detail else f'Git {args[0]} exited with code {result.returncode}.')
    return result.stdout.strip()


def _check_repo(repo: Path, branch: str) -> str | None:
    if Path(_git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo:
        raise website.WebsiteError('Choose the root folder of the site Git repository.')
    reference = f'refs/heads/{branch}'
    if any(row == f'branch {reference}' for row in _git(repo, 'worktree', 'list', '--porcelain').splitlines()):
        raise website.WebsiteError(f'The website source branch {branch} is checked out. Make it available for the publishing worktree, then continue.')
    _git(repo, 'rev-parse', '--verify', reference)
    upstream = _git(repo, 'remote').splitlines()
    if 'origin' in upstream:
        return 'origin'
    if len(upstream) > 1:
        raise website.WebsiteError('The website has multiple remotes. Configure which one is origin, then continue.')
    return upstream[0] if upstream else None


def start(piece: dict, version: dict, campaign: dict | None, account: dict, body: str) -> str:
    from mc import desk_tick as tick
    from mc import desk_pieces as pieces

    key = (piece['id'], version['id'])
    temp: Path | None = None
    repo: Path | None = None
    worktree: Path | None = None
    project = tick._project_of(piece, campaign) or 'workspace'

    def cleanup() -> None:
        _active.discard(key)
        try:
            if repo is not None and worktree is not None and worktree.exists():
                _git(repo, 'worktree', 'remove', '--force', str(worktree))
            if temp is not None:
                temp.rmdir()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            _log(f'[desk website] could not clean up the publishing worktree: {error}', level='error')

    def fail(message: str) -> str:
        try:
            pieces.transition_version(*key, to='failed', expect='sending',
                                      failure=tick._failure(message, code='website'))
            return 'failed'
        finally:
            cleanup()

    def checked(label, continuation):
        def finished(result: dict):
            with tick._send_lock:
                try:
                    if result['timed_out']:
                        fail(f'{label} timed out. Check the website setup, then continue publishing.')
                    elif result['exit_code'] != 0:
                        fail(f'{label} exited with code {result["exit_code"]}. Check the website setup, then continue publishing.')
                    else:
                        continuation()
                except Exception as error:
                    _log(f'[desk website] {label} for {key[1]} failed: {error}', level='error')
                    fail(str(error))
        return finished

    try:
        if (version.get('approved') or {}).get('publish_now') is not True:
            raise website.WebsiteError('Press Publish now to approve this website release.')
        site = website.config(account)
        repo = Path(site['repo']).resolve()
        branch = site['branch']
        upstream = _check_repo(repo, branch)
        build_argv = jobs.shell_argv(site['build'])
        deploy_argv = jobs.shell_argv(site['deploy'])
        temp = Path(tempfile.mkdtemp(prefix='clayrune-site-')).resolve()
        worktree = temp / 'site'
        _git(repo, 'worktree', 'add', '--', str(worktree), branch)
        paths, url, title = website.prepare(worktree, site, piece, version, body)
        if paths:
            _git(worktree, 'add', '--', *paths)
            _git(worktree, 'commit', '-m', f'Publish {" ".join(title.split())}', '--', *paths)
        checkout = worktree
        sha = _git(checkout, 'rev-parse', 'HEAD')
        if _git(checkout, 'status', '--porcelain'):
            raise website.WebsiteError('The publish worktree has uncommitted files. Check the website Git configuration.')
        _active.add(key)

        def delivered():
            now = tick._now()
            website.confirm(url, title)
            receipt = {'item_id': key[1], 'post_id': sha, 'platform': 'blog', 'permalink': url,
                       'body': body, 'posted_at': now.isoformat(), 'verified_at': now.isoformat(),
                       'website_title': title}
            try:
                tick._complete_from_receipt(piece, version, campaign, account, receipt, attended=True, now=now)
            finally:
                cleanup()

        def deployed():
            if upstream is None:
                delivered()
            else:
                jobs.start('Push website', ['git', 'push', upstream, f'{sha}:refs/heads/{branch}'],
                           checkout, project, key[1], checked('Website push', delivered))

        def deploy():
            snapshot = tick._snapshot(*key)
            if not snapshot or snapshot[2].get('state') != 'sending':
                cleanup()
                return
            store, current, approved, camp, acc = snapshot
            reason = tick._refusal(store, current, approved, camp, acc, tick._now(), attended=True, publish_now=True)
            if reason or not website.is_website(acc):
                fail(str(reason or 'The website connection changed. Review the post again.'))
                return
            if _git(checkout, 'rev-parse', 'HEAD') != sha or _git(checkout, 'diff', '--name-only', 'HEAD'):
                fail('The build changed committed site source. Fix the build command, then continue publishing.')
                return
            jobs.start('Deploy website', deploy_argv, checkout, project, key[1], checked('Website deploy', deployed))

        def built():
            if upstream is None:
                deploy()
            else:
                jobs.start('Check website push', ['git', 'push', '--dry-run', upstream, f'{sha}:refs/heads/{branch}'],
                           checkout, project, key[1], checked('Website push check', deploy))

        jobs.start('Build website', build_argv, checkout, project, key[1], checked('Website build', built))
        return 'sending'
    except Exception as error:
        _log(f'[desk website] could not start release for {key[1]}: {error}', level='error')
        return fail(str(error))
