"""Tracked MCP runtime overrides stay local; all repos are throwaway."""
import json
from pathlib import Path
import subprocess

import pytest

import mc.agent_worktree as w
import mc.worktree_mcp as mcp


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          stdin=subprocess.DEVNULL).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'config', 'user.name', 'Test')
    git(root, 'config', 'user.email', 'test@example.invalid')
    (root / '.gitignore').write_text('.clayrune/\n', encoding='utf-8')
    (root / 'app.py').write_text('original\n', encoding='utf-8')
    git(root, 'add', '.gitignore', 'app.py')
    git(root, 'commit', '-qm', 'baseline')
    monkeypatch.setattr(w._sync, '_data_root', tmp_path)
    logs = []
    monkeypatch.setattr(w, '_log', logs.append)
    monkeypatch.setattr(w, '_log_activity', None)
    monkeypatch.setattr(w, '_live_processes', None)
    return root, {'id': 'mcp-test', 'project_path': str(root)}, logs


def config(root, *, tracked=True, backslash=False):
    path = str(root) if backslash else root.as_posix()
    (root / '.mcp.json').write_text(json.dumps({
        'mcpServers': {'filesystem': {'args': ['filesystem-server', path]}},
    }) + '\n', encoding='utf-8')
    if tracked:
        git(root, 'add', '.mcp.json')
    else:
        with (root / '.gitignore').open('a', encoding='utf-8') as stream:
            stream.write('.mcp.json\n')
        git(root, 'add', '.gitignore')
    git(root, 'commit', '-qm', 'MCP config')
    return (root / '.mcp.json').read_bytes()


@pytest.mark.parametrize('backslash', [False, True])
def test_tracked_override_stays_out_of_commits_and_merge(repo, backslash):
    root, project, _ = repo
    original = config(root, backslash=backslash)
    ok, path = w.create(project, 'mcp1')
    assert ok, path
    wt = Path(path)
    args = json.loads((wt / '.mcp.json').read_text(encoding='utf-8'))[
        'mcpServers']['filesystem']['args']
    assert Path(args[-1]) == wt
    assert git(wt, 'status', '--porcelain') == b''
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'S ')
    assert git(root, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    assert git(wt, 'show', ':.mcp.json') == git(root, 'show', 'HEAD:.mcp.json')
    local_config = (wt / '.mcp.json').read_bytes()
    assert w.create(project, 'mcp1') == (True, str(wt))
    assert (wt / '.mcp.json').read_bytes() == local_config

    (wt / 'app.py').write_text('agent change\n', encoding='utf-8')
    # Ordinary bulk staging and commit -a must never capture the local paths.
    git(wt, 'add', '--update')
    git(wt, 'commit', '-qam', 'agent code')
    assert git(wt, 'diff', 'master', 'HEAD', '--', '.mcp.json') == b''
    assert git(wt, 'show', 'HEAD:.mcp.json') == git(root, 'show', 'HEAD:.mcp.json')

    status, detail = w.merge_back(project, 'mcp1')
    assert status == 'clean', detail
    assert (root / 'app.py').read_text(encoding='utf-8') == 'agent change\n'
    assert (root / '.mcp.json').read_bytes() == original
    assert git(root, 'status', '--porcelain') == b''
    assert not w.has_unmerged_work(project, 'mcp1')
    assert w.remove(project, 'mcp1', delete_branch=True)[0]


def test_ignored_config_keeps_existing_copy_and_retarget_behavior(repo):
    root, project, _ = repo
    original = config(root, tracked=False)
    ok, path = w.create(project, 'ignored')
    assert ok, path
    wt = Path(path)
    assert 'ignored' in (wt / '.mcp.json').read_text(encoding='utf-8')
    assert git(wt, 'ls-files', '--', '.mcp.json') == b''
    assert git(wt, 'status', '--porcelain') == b''
    assert (root / '.mcp.json').read_bytes() == original


@pytest.mark.parametrize('staged', [False, True])
def test_existing_config_edits_are_not_hidden(repo, staged):
    root, project, logs = repo
    config(root)
    ok, path = w.create(project, 'edited', isolated=True)
    assert ok, path
    wt = Path(path)
    with (wt / '.mcp.json').open('a', encoding='utf-8') as stream:
        stream.write('genuine edit\n')
    if staged:
        git(wt, 'add', '.mcp.json')
    before = (wt / '.mcp.json').read_bytes()
    assert not w.retarget_mcp(project, wt)
    assert (wt / '.mcp.json').read_bytes() == before
    assert git(wt, 'status', '--porcelain')
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    assert any('refusing to hide' in line for line in logs)


def test_protection_failure_refuses_launch_without_rewriting(repo, monkeypatch):
    root, project, logs = repo
    original = config(root)
    run = w._sync.git_run

    def reject_skip(cwd, args, **kwargs):
        if args[:2] == ['update-index', '--skip-worktree']:
            return False, 'index locked'
        return run(cwd, args, **kwargs)

    monkeypatch.setattr(mcp.project_sync, 'git_run', reject_skip)
    ok, message = w.create(project, 'failed')
    assert not ok and 'MCP retarget failed' in message
    wt = w.worktree_path(project, 'failed')
    assert wt is not None and wt.exists()
    assert (wt / '.mcp.json').read_bytes() == original
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    assert any('index locked' in line for line in logs)
    # A previously failed tree must not bypass retargeting on create/reuse.
    assert not w.create(project, 'failed')[0]
    monkeypatch.undo()
    assert w.create(project, 'failed')[0]
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'S ')


def test_write_failure_restores_index_flag(repo, monkeypatch):
    root, project, logs = repo
    config(root)
    ok, path = w.create(project, 'writefail', isolated=True)
    assert ok, path
    wt = Path(path)
    before = (wt / '.mcp.json').read_bytes()
    write = Path.write_text

    def fail_write(self, *args, **kwargs):
        if self == wt / '.mcp.json':
            raise OSError('disk full')
        return write(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'write_text', fail_write)
    assert not w.retarget_mcp(project, wt)
    assert (wt / '.mcp.json').read_bytes() == before
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    assert any('disk full' in line for line in logs)


@pytest.mark.parametrize('outcome', ['dirty', 'skipped'])
def test_merge_back_logs_dirty_and_skipped_outcomes(repo, outcome):
    root, project, logs = repo
    config(root)
    ok, path = w.create(project, 'logtest')
    assert ok, path
    wt = Path(path)
    (wt / 'app.py').write_text('agent change\n', encoding='utf-8')
    if outcome == 'skipped':
        git(wt, 'add', 'app.py')
        git(wt, 'commit', '-qm', 'agent change')
        (root / 'app.py').write_text('main change\n', encoding='utf-8')
    status, detail = w.merge_back(project, 'logtest')
    assert status == outcome, detail
    assert any(f'merge-back logtest {outcome}:' in line and detail in line for line in logs)


def legacy_tree(root, project, name, extra=''):
    """A pre-fix worktree: path already rewritten on disk, no skip-worktree."""
    ok, path = w.create(project, name, isolated=True)
    assert ok, path
    wt = Path(path)
    base = root.as_posix()
    raw = (wt / '.mcp.json').read_text(encoding='utf-8')
    (wt / '.mcp.json').write_text(mcp._rewrite(raw, base, wt) + extra, encoding='utf-8')
    assert git(wt, 'status', '--porcelain') != b''
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    return wt


def test_existing_retargeted_tree_gets_skip_worktree(repo):
    root, project, _ = repo
    config(root)
    wt = legacy_tree(root, project, 'legacy')
    local = (wt / '.mcp.json').read_bytes()
    assert w.create(project, 'legacy') == (True, str(wt))
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'S ')
    assert git(wt, 'status', '--porcelain') == b''
    assert (wt / '.mcp.json').read_bytes() == local
    # Idempotent on an already-protected tree.
    assert w.create(project, 'legacy') == (True, str(wt))
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'S ')


def test_existing_retargeted_tree_with_other_edit_stays_visible(repo):
    root, project, _ = repo
    config(root)
    wt = legacy_tree(root, project, 'legacyedit', extra='genuine edit\n')
    before = (wt / '.mcp.json').read_bytes()
    assert w.create(project, 'legacyedit') == (True, str(wt))
    assert git(wt, 'ls-files', '-v', '--', '.mcp.json').startswith(b'H ')
    assert git(wt, 'status', '--porcelain') != b''
    assert (wt / '.mcp.json').read_bytes() == before
