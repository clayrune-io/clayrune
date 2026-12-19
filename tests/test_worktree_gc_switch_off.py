"""MC-1289: turning separate agent copies off must not strand the copies made
while it was on. Startup gc runs with the switch off, under the same rule as
with it on: work that is not on the main branch is never removed. Throwaway git
repos only (fixtures from test_agent_worktree)."""
import threading
from pathlib import Path

import pytest

import mc.agent_worktree as w
from test_agent_worktree import _git, _register, project, repo  # noqa: F401


def _startup_gc(server, monkeypatch, projects, switch):
    monkeypatch.setitem(server.CONFIG, 'worktree_isolation_enabled', switch)
    monkeypatch.setattr(server, 'load_projects', lambda: projects)
    server._worktree_gc_snapshot_on_startup()
    for t in threading.enumerate():
        if t.name == 'worktree-gc-background':
            t.join(timeout=60)
            assert not t.is_alive()


@pytest.mark.parametrize('switch', [False, True])
def test_startup_gc_reaps_and_preserves_the_same_with_the_switch_off(
        project, monkeypatch, switch):  # noqa: F811
    import server
    main = Path(project['project_path'])
    _, clean = w.create(project, 'clean1')
    _, dirty = w.create(project, 'dirty1')
    (Path(dirty) / 'app.py').write_text('unsaved agent work', encoding='utf-8')
    _, done = w.create(project, 'done1')
    (Path(done) / 'new.py').write_text('x = 1\n', encoding='utf-8')
    _git(done, 'add', 'new.py')
    _git(done, 'commit', '-q', '-m', 'agent work')
    sha = _git(done, 'rev-parse', 'HEAD')

    _startup_gc(server, monkeypatch, [project], switch)

    assert not Path(clean).exists()
    assert (Path(dirty) / 'app.py').read_text(encoding='utf-8') == 'unsaved agent work'
    on_main = _git(main, 'merge-base', '--is-ancestor', sha, 'master', check=False) == '' and \
        (main / 'new.py').exists()
    assert on_main or Path(done).exists(), 'committed agent work was lost'
    w.remove(project, 'dirty1', delete_branch=True, force=True)


def test_no_copies_starts_no_background_work(project, monkeypatch):  # noqa: F811
    import server
    started = []
    monkeypatch.setattr(server, '_worktree_gc_background_run', started.append)
    _startup_gc(server, monkeypatch, [project], False)
    assert started == []
