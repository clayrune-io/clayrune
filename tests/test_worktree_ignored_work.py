"""Ignored work survives session-end removal and startup GC (throwaway repos)."""
from pathlib import Path
import os
import subprocess

import pytest

import mc.agent_worktree as w
import mc.worktree_ignored_work as ignored


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True,
                          capture_output=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'master')
    git(repo, 'config', 'user.name', 'Test')
    git(repo, 'config', 'user.email', 'test@example.invalid')
    (repo / '.gitignore').write_text(
        '.clayrune/\ndocs/_journal/\ntools/_*\nhidden/\n*cache*/\n'
        'node_modules/\n.venv/\nvenv/\nbuild/\ndist/\n*.pyc\n'
        'data/projects/\ndata/uploads/\nconfig.json\n.mcp.json\n'
        'shared/\n_scratch/\n/AGENTS.md\n', encoding='utf-8')
    (repo / 'app.py').write_text('original\n', encoding='utf-8')
    git(repo, 'add', '.gitignore', 'app.py')
    git(repo, 'commit', '-qm', 'baseline')
    project = {'id': 'ignored-test', 'project_path': str(repo)}
    ok, path = w.create(project, 'ignored1', isolated=True)
    assert ok, path
    monkeypatch.setattr(w._sync, '_data_root', tmp_path)
    monkeypatch.setattr(w, '_live_processes', None)
    return project, Path(path)


def write(wt, rel):
    path = wt / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('only copy\n', encoding='utf-8')
    return path


@pytest.mark.parametrize('rel', [
    'docs/_journal/x.md', 'tools/_x.py', 'hidden/nested/result.json',
    'hidden/space and "quotes".txt' if os.name != 'nt'
    else 'hidden/space and unicode-\u2603.txt',
    ' __pycache__/irreplaceable.md', 'hidden/line\nbreak.txt',
])
def test_ignored_output_blocks_automatic_removal(tree, rel):
    project, wt = tree
    # Windows refuses newlines in filenames; quoted/Unicode paths are covered.
    if '\n' in rel and os.name == 'nt':
        pytest.skip('Windows filenames cannot contain newlines')
    path = write(wt, rel)
    assert git(wt, 'status', '--porcelain').stdout == b''
    assert w.has_unmerged_work(project, 'ignored1')
    ok, msg = w.remove(project, 'ignored1', delete_branch=True)
    assert not ok and msg.startswith('refused:'), msg
    assert path.read_text(encoding='utf-8') == 'only copy\n'
    assert w.branch_exists(project, 'ignored1')


@pytest.mark.parametrize('rel', [
    '__pycache__/app.pyc', 'node_modules/pkg/index.js', '.pytest_cache/v/cache',
    'hidden/__pycache__/app.pyc', 'hidden/node_modules/pkg/index.js',
    'build/generated.py', 'dist/app.js', 'hidden/compiled.pyc',
    '.venv/lib/package.py', 'venv/lib/package.py',
])
def test_cache_only_worktrees_are_still_removed(tree, rel):
    project, wt = tree
    write(wt, rel)
    assert not w.has_unmerged_work(project, 'ignored1')
    ok, msg = w.remove(project, 'ignored1', delete_branch=True)
    assert ok, msg
    assert not wt.exists()


def test_only_a_generated_context_mirror_is_disposable(tree):
    from mc.vendor_context_sync import expected_mirror_text
    project, wt = tree
    mirror = write(wt, 'AGENTS.md')  # hand-written: no marker
    assert w.has_unmerged_work(project, 'ignored1')
    mirror.write_text(expected_mirror_text('rules\n', 'AGENTS.md'), encoding='utf-8')
    assert not w.has_unmerged_work(project, 'ignored1')
    nested = write(wt, 'hidden/AGENTS.md')
    nested.write_bytes(mirror.read_bytes())
    assert w.has_unmerged_work(project, 'ignored1')


def test_tracked_edit_still_blocks_removal(tree):
    project, wt = tree
    write(wt, 'app.py')
    assert w.has_unmerged_work(project, 'ignored1')
    assert not w.remove(project, 'ignored1')[0]
    assert (wt / 'app.py').exists()


@pytest.mark.parametrize('custom', [False, True])
def test_shared_runtime_is_excluded(tree, custom):
    project, wt = tree
    if custom:
        project['worktree_shared_runtime'] = ['shared']
        write(wt, 'shared/state.json')
    else:
        for rel in ('data/projects/state.json', 'data/uploads/image.png',
                    'config.json', '.mcp.json'):
            write(wt, rel)
    assert not w.has_unmerged_work(project, 'ignored1')
    assert w.remove(project, 'ignored1')[0]


def test_linked_ignored_directory_is_never_traversed(tree, tmp_path):
    project, wt = tree
    target = tmp_path / 'external'
    target.mkdir()
    original = write(target, 'keep.md')
    (wt / 'hidden').mkdir()
    link = wt / 'hidden' / 'runtime'
    assert w._link_dir(link, target)
    assert not w.has_unmerged_work(project, 'ignored1')
    assert w.remove(project, 'ignored1')[0]
    assert original.read_text(encoding='utf-8') == 'only copy\n'


@pytest.mark.parametrize('use_cache', [False, True])
def test_startup_gc_preserves_ignored_work_and_releases_after_move(tree, use_cache):
    project, wt = tree
    journal = write(wt, 'docs/_journal/x.md')
    for _ in range(2):
        out = w.gc_stale(project, (), merge_first=True, use_cache=use_cache)
        assert out['removed'] == 0 and out['preserved'] == ['ignored1']
        assert journal.read_text(encoding='utf-8') == 'only copy\n'
    journal.rename(wt.parent.parent.parent / 'rescued.md')
    out = w.gc_stale(project, (), merge_first=True, use_cache=use_cache)
    assert out['removed'] == 1 and out['preserved'] == []
    assert not wt.exists()


def test_failed_git_inspection_keeps_worktree(tree, monkeypatch):
    project, wt = tree
    run = subprocess.run

    def fail_ls_files(args, **kwargs):
        if args[:2] == ['git', 'ls-files']:
            return subprocess.CompletedProcess(args, 128, b'', b'cannot read index')
        return run(args, **kwargs)

    monkeypatch.setattr(ignored.subprocess, 'run', fail_ls_files)
    assert w.has_unmerged_work(project, 'ignored1')
    assert not w.remove(project, 'ignored1')[0]
    assert wt.exists()
    assert w._fingerprint(project, wt) is None


def test_failed_directory_inspection_keeps_worktree(tree, monkeypatch):
    project, wt = tree
    journal = write(wt, 'docs/_journal/x.md')
    scandir = ignored.os.scandir

    def denied(path):
        if Path(path) == journal.parent:
            raise PermissionError('denied')
        return scandir(path)

    monkeypatch.setattr(ignored.os, 'scandir', denied)
    assert w.has_unmerged_work(project, 'ignored1')
    assert not w.remove(project, 'ignored1')[0]
    assert journal.exists()


@pytest.mark.parametrize('switch', [False, True])
def test_server_startup_cleanup_keeps_a_copy_whose_only_work_is_ignored(
        tree, monkeypatch, switch):
    """13b280eb: startup cleanup runs with the isolation switch off too, so it
    reaches copies nobody is using. One keeps a journal, one is finished."""
    from test_worktree_gc_switch_off import _startup_gc
    import server
    project, wt = tree
    journal = write(wt, 'docs/_journal/x.md')
    ok, finished = w.create(project, 'finished1', isolated=True)
    assert ok, finished
    for _ in range(2):  # the second start reads the cached verdict
        _startup_gc(server, monkeypatch, [project], switch)
        assert not Path(finished).exists()
        assert journal.read_text(encoding='utf-8') == 'only copy\n'
        assert w.branch_exists(project, 'ignored1')
