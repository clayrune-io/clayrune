"""mc/unpushed_alarm.py: a release branch left ahead of its remote."""

import os
import subprocess
import threading
import time

import pytest

from mc import health_notice
from mc.unpushed_alarm import UnpushedAlarm

DAY = 86400


def _git(repo, args, when=None):
    env = dict(os.environ)
    if when:
        env['GIT_COMMITTER_DATE'] = env['GIT_AUTHOR_DATE'] = f'@{int(when)} +0000'
    r = subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                        *args], cwd=str(repo), capture_output=True, text=True, env=env)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def _commit(repo, when, name='f'):
    (repo / f'{name}{time.time_ns()}').write_text('x', encoding='utf-8')
    assert _git(repo, ['add', '-A'])[0]
    ok, out = _git(repo, ['commit', '-q', '-m', 'c'], when)
    assert ok, out


class FakePush:
    def __init__(self):
        self._notif_lock = threading.Lock()
        self.rows, self.pushed = [], []

    def _append_notification(self, **kw):
        self.rows.append(kw)
        return True

    def _notify_push(self, title, body, **kw):
        self.pushed.append(body)

    def _load_notifications(self):
        return list(self.rows)

    def _save_notifications(self, items):
        self.rows = list(items)


@pytest.fixture
def push(tmp_path):
    p = FakePush()
    health_notice.wire(tmp_path / 'health_alarms.json', p)
    yield p
    health_notice.wire(tmp_path / 'unused.json', None)


@pytest.fixture
def repo(tmp_path):
    """A clone with one pushed commit, three days old."""
    remote, work = tmp_path / 'remote.git', tmp_path / 'work'
    assert _git(tmp_path, ['init', '-q', '--bare', '-b', 'master', str(remote)])[0]
    assert _git(tmp_path, ['clone', '-q', str(remote), str(work)])[0]
    assert _git(work, ['checkout', '-q', '-B', 'master'])[0]
    _commit(work, time.time() - 3 * DAY)
    assert _git(work, ['push', '-q', '-u', 'origin', 'master'])[0]
    return work


def alarm(*projects):
    return UnpushedAlarm(load_projects=lambda: list(projects), git=_git)


def project(path, **over):
    return {'id': 'p1', 'name': 'Demo', 'project_path': str(path), **over}


def test_nothing_local_is_silent(push, repo):
    alarm(project(repo)).check()
    assert push.rows == []


def test_recent_commits_are_silent(push, repo):
    _commit(repo, time.time())
    alarm(project(repo)).check()
    assert push.rows == []


def test_old_unpushed_raises_once_with_count_then_clears_on_push(push, repo):
    now = time.time()
    _commit(repo, now)
    _commit(repo, now)
    watch = alarm(project(repo))
    watch.check(now + DAY + 60)
    watch.check(now + DAY + 1860)
    assert len(push.rows) == 1 and len(push.pushed) == 1
    assert push.rows[0]['body'] == ('Demo: master has been ahead of origin/master for over '
                                    'a day, by 2 commits.')
    assert _git(repo, ['push', '-q'])[0]
    watch.check(now + DAY + 3660)
    assert push.rows == [] and health_notice.active() == []


def test_old_commit_landing_now_starts_the_clock_now(push, repo):
    """A fast-forward of a week-old branch has not been unpushed for a week."""
    assert _git(repo, ['checkout', '-q', '-b', 'feature'])[0]
    _commit(repo, time.time() - 7 * DAY)
    assert _git(repo, ['checkout', '-q', 'master'])[0]
    assert _git(repo, ['merge', '-q', '--ff-only', 'feature'])[0]
    alarm(project(repo)).check()
    assert push.rows == []
    alarm(project(repo)).check(time.time() + DAY + 60)
    assert len(push.rows) == 1


def test_other_branch_ahead_is_silent(push, repo):
    assert _git(repo, ['checkout', '-q', '-b', 'feature'])[0]
    _commit(repo, time.time())
    alarm(project(repo)).check(time.time() + 2 * DAY)
    assert push.rows == []


def test_no_remote_is_silent(push, tmp_path):
    solo = tmp_path / 'solo'
    solo.mkdir()
    assert _git(solo, ['init', '-q', '-b', 'master'])[0]
    _commit(solo, time.time() - 9 * DAY)
    alarm(project(solo)).check()
    assert push.rows == []


def test_not_a_repository_and_no_path_are_silent(push, tmp_path):
    alarm(project(tmp_path), {'id': 'p2'}).check()
    assert push.rows == []


def test_configured_base_branch_is_the_one_checked(push, repo):
    assert _git(repo, ['checkout', '-q', '-b', 'release'])[0]
    assert _git(repo, ['push', '-q', '-u', 'origin', 'release'])[0]
    _commit(repo, time.time())
    alarm(project(repo, worktree_base_branch='release')).check(time.time() + 2 * DAY)
    assert 'release has been ahead of origin/release' in push.rows[0]['body']


def test_git_failure_keeps_the_notice_and_is_logged(push, repo, monkeypatch):
    from mc import unpushed_alarm
    _commit(repo, time.time())
    alarm(project(repo)).check(time.time() + 2 * DAY)
    logged = []
    monkeypatch.setattr(unpushed_alarm, '_log', lambda m, **k: logged.append(m))

    def broken(r, args):
        if args[0] == 'rev-list':
            return False, 'boom'
        return _git(r, args)

    UnpushedAlarm(load_projects=lambda: [project(repo)], git=broken).check()
    assert len(push.rows) == 1
    assert logged and 'boom' in logged[0]


def test_muted_project_gets_the_inbox_row_only(tmp_path, repo):
    p = FakePush()
    health_notice.wire(tmp_path / 'muted.json', p, wants_push=lambda pid: False)
    _commit(repo, time.time())
    alarm(project(repo)).check(time.time() + 2 * DAY)
    assert len(p.rows) == 1 and p.pushed == []


def test_a_check_that_raises_does_not_stop_the_others(monkeypatch):
    from mc import health_watch
    logged, ran = [], []
    monkeypatch.setattr(health_watch, '_log', lambda m, **k: logged.append(m))

    def bad():
        raise RuntimeError('nope')

    checks = [{'name': 'bad', 'every': 10, 'fn': bad},
              {'name': 'good', 'every': 10, 'fn': lambda: ran.append(1)}]
    health_watch.run_due(checks, 0)
    health_watch.run_due(checks, 5)
    health_watch.run_due(checks, 11)
    assert ran == [1, 1]
    assert len(logged) == 2 and 'nope' in logged[0]
