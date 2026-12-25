"""Release one approved site version from a clean Git worktree.

`desk_tick` starts it after the same checks as any other post: a person's Publish
now, or, at the set time, the approval that covers that time (or the campaign's
Autopilot). The checks run again just before the deploy.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from mc import desk_website as website
from mc import desk_website_git as site_git
from mc import desk_website_jobs as jobs
from mc.core import _log

# Only read and written under the Desk send lock. An async job keeps its version
# in flight across tick passes. A restarted server treats it as interrupted.
_active: dict[tuple[str, str], Path] = {}


def in_flight(piece_id: str, version_id: str) -> bool:
    return (piece_id, version_id) in _active


def busy(account: dict | None) -> bool:
    """Another post is being published to this site. A scheduled post waits for it."""
    if not _active:
        return False
    try:
        return Path(website.config(account or {})['repo']).resolve() in _active.values()
    except website.WebsiteError:
        return False        # `start` says what is wrong with the setup


def start(piece: dict, version: dict, campaign: dict | None, account: dict, body: str, *,
          attended: bool, publish_now: bool) -> str:
    from mc import desk_tick as tick
    from mc import desk_pieces as pieces

    key = (piece['id'], version['id'])
    temp: Path | None = None
    repo: Path | None = None
    worktree: Path | None = None
    project = tick._project_of(piece, campaign) or 'workspace'

    def cleanup() -> None:
        _active.pop(key, None)
        try:
            if repo is not None and worktree is not None and worktree.exists():
                site_git.git(repo, 'worktree', 'remove', '--force', str(worktree))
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
        site = website.config(account)
        repo = Path(site['repo']).resolve()
        if repo in _active.values():
            raise website.WebsiteError('Another post is publishing to this website. Wait for it to finish, then continue publishing.')
        reference, base, upstream = site_git.source(repo)
        build_argv = jobs.shell_argv(site['build'])
        deploy_argv = jobs.shell_argv(site['deploy'])
        temp = Path(tempfile.mkdtemp(prefix='clayrune-site-')).resolve()
        worktree = temp / 'site'
        site_git.git(repo, 'worktree', 'add', '--detach', '--', str(worktree), base)
        paths, url, title = website.prepare(worktree, site, piece, version, body)
        if paths:
            site_git.git(worktree, 'add', '--', *paths)
            site_git.git(worktree, 'commit', '-m', f'Publish {" ".join(title.split())}', '--', *paths)
        checkout = worktree
        sha = site_git.git(checkout, 'rev-parse', 'HEAD')
        if site_git.git(checkout, 'status', '--porcelain'):
            raise website.WebsiteError('The publish worktree has uncommitted files. Check the website Git configuration.')
        try:
            site_git.fast_forward(repo, reference, base, sha)
        except site_git.BranchMoved as moved:
            site_git.rebase(checkout, base, moved.head)
            paths, _, _ = website.prepare(checkout, site, piece, version, body)
            if paths:
                raise website.WebsiteError('The site branch no longer contains the approved post. Choose Continue publishing to prepare it again.')
            sha = site_git.git(checkout, 'rev-parse', 'HEAD')
            site_git.fast_forward(repo, reference, moved.head, sha)
        source_repo = repo
        _active[key] = source_repo

        def delivered():
            now = tick._now()
            website.confirm(url, title)
            receipt = {'item_id': key[1], 'post_id': sha, 'platform': 'blog', 'permalink': url,
                       'body': body, 'posted_at': now.isoformat(), 'verified_at': now.isoformat(),
                       'website_title': title}
            try:
                tick._complete_from_receipt(piece, version, campaign, account, receipt, attended=attended, now=now)
            finally:
                cleanup()

        def deployed():
            if upstream is None:
                delivered()
            else:
                jobs.start('Push website', ['git', 'push', upstream, f'{sha}:{reference}'],
                           checkout, project, key[1], checked('Website push', delivered))

        def deploy():
            snapshot = tick._snapshot(*key)
            if not snapshot or snapshot[2].get('state') != 'sending':
                cleanup()
                return
            store, current, approved, camp, acc = snapshot
            reason = tick._autopilot.decide(store, current, approved, camp, acc, tick._now(), attended=attended,
                                            publish_now=publish_now, sending=True).reason
            if reason or not website.is_website(acc):
                fail(str(reason or 'The website connection changed. Review the post again.'))
                return
            if site_git.git(checkout, 'rev-parse', 'HEAD') != sha or site_git.git(checkout, 'diff', '--name-only', 'HEAD'):
                fail('The build changed committed site source. Fix the build command, then continue publishing.')
                return
            latest = site_git.branch_head(source_repo, reference)
            if latest != sha:
                raise site_git.BranchMoved(latest)
            jobs.start('Deploy website', deploy_argv, checkout, project, key[1], checked('Website deploy', deployed))

        def built():
            if upstream is None:
                deploy()
            else:
                jobs.start('Check website push', ['git', 'push', '--dry-run', upstream, f'{sha}:{reference}'],
                           checkout, project, key[1], checked('Website push check', deploy))

        jobs.start('Build website', build_argv, checkout, project, key[1], checked('Website build', built))
        return 'sending'
    except Exception as error:
        _log(f'[desk website] could not start release for {key[1]}: {error}', level='error')
        return fail(str(error))
