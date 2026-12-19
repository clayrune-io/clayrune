"""mc/stale_code.py: the running server is older than its checkout."""

import subprocess

import pytest

from mc import behavior_tail, stale_code


def _run(cwd, *args):
    subprocess.run(['git', *args], cwd=str(cwd), check=True, capture_output=True)


def _git(args, cwd, timeout=30):
    r = subprocess.run(['git', *args], cwd=str(cwd), capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def _commit(repo, path, text):
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding='utf-8')
    _run(repo, 'add', path)
    _run(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
         'commit', '-q', '-m', path)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / 'install'
    r.mkdir()
    _run(r, 'init', '-q', '-b', 'master')
    _commit(r, 'server.py', 'x = 1\n')
    monkeypatch.setattr(stale_code, '_CACHE_S', 0)
    stale_code.capture(r, git=_git, load_project=lambda pid: {
        'project_path': str(r if pid == 'self' else tmp_path / 'other')})
    yield r
    stale_code.capture(tmp_path / 'not-a-repo', git=_git)


def test_fresh_boot_is_not_stale(repo):
    assert stale_code.status()['stale'] is False


@pytest.mark.parametrize('path', ['mc/thing.py', 'server.py', 'steward/fence.py',
                                  'agent_helper.py', 'requirements.txt'])
def test_server_side_commit_is_stale(repo, path):
    _commit(repo, path, 'y = 2\n')
    st = stale_code.status()
    assert st['stale'] is True
    assert st['commits'] == 1
    assert st['files'] == [path]
    assert 'until a restart' in st['message']


@pytest.mark.parametrize('path', ['static/js/app.js', 'docs/a.md', 'tests/test_x.py',
                                  'tools/x.py', 'CHANGELOG.md'])
def test_non_server_commit_is_not_stale(repo, path):
    _commit(repo, path, 'z\n')
    assert stale_code.status()['stale'] is False


def test_reverted_change_is_not_stale(repo):
    _commit(repo, 'server.py', 'x = 2\n')
    assert stale_code.status()['stale'] is True
    _commit(repo, 'server.py', 'x = 1\n')
    assert stale_code.status()['stale'] is False


def test_restart_clears_it(repo):
    _commit(repo, 'server.py', 'x = 3\n')
    assert stale_code.status()['stale'] is True
    stale_code.capture(repo, git=_git)
    assert stale_code.status()['stale'] is False


def test_no_git_directory_is_silent(tmp_path):
    stale_code.capture(tmp_path, git=_git)
    assert stale_code.status() == {'stale': False}


def test_git_failure_is_logged_not_raised(repo, monkeypatch):
    logged = []
    monkeypatch.setattr(stale_code, '_log', lambda m, **k: logged.append(m))
    monkeypatch.setattr(stale_code, '_git', lambda *a: (128, 'boom'))
    assert stale_code.status()['stale'] is False
    assert logged and 'boom' in logged[0]


def test_agent_line_only_for_the_install_project(repo):
    _commit(repo, 'mc/a.py', 'a = 1\n')
    assert 'RUNNING CODE IS OLD' in stale_code.agent_line('self')
    assert stale_code.agent_line('somebody-else') == ''
    assert stale_code.agent_line('') == ''


def test_tail_carries_the_line_and_stays_last(repo):
    plain = behavior_tail.render(project_id='self')
    _commit(repo, 'mc/a.py', 'a = 1\n')
    out = behavior_tail.render(project_id='self')
    assert out.startswith('--- RUNNING CODE IS OLD ---')
    assert out.endswith(plain)
    assert behavior_tail.render(project_id='somebody-else') == plain
    # the follow-up sites pass only the session, which names its project
    assert 'RUNNING CODE IS OLD' in behavior_tail.render(session={'project_id': 'self'})
