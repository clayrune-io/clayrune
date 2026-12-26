"""MC-1225: a Floor poll's disk work must not multiply by the number of projects."""
from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask

import mc.characters as chars
import mc.test_run_store as store_mod
from mc.blueprints import floor_routes as fr


def _agent(folder: Path, name: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{name}.md').write_text(f'---\nname: {name}\ndescription: d\n---\nbody\n', encoding='utf-8')


@pytest.fixture()
def board(tmp_path, monkeypatch):
    for name in ('agent_sessions', 'load_projects', 'list_characters', 'LABELS_PATH'):
        monkeypatch.setattr(fr, name, getattr(fr, name))
    pool = tmp_path / 'global'
    monkeypatch.setattr(chars, 'GLOBAL_AGENTS_DIR', pool)
    for name in ('ash', 'bram', 'fenn'):
        _agent(pool, name)
    projects = []
    for i in range(6):
        path = tmp_path / f'p{i}'
        path.mkdir()
        projects.append({'id': f'p{i}', 'name': f'P{i}', 'project_path': str(path)})
    _agent(tmp_path / 'p2' / '.claude' / 'agents', 'local')
    _agent(tmp_path / 'p4' / '.claude' / 'agents', 'ash')  # same name as a global
    fr.wire(agent_sessions_ref={}, load_projects_fn=lambda: projects,
            list_characters_fn=chars.list_characters)
    app = Flask(__name__)
    app.register_blueprint(fr.bp)
    return app.test_client()


def test_each_agent_file_is_read_once_per_floor_poll(board, monkeypatch):
    reads: list[str] = []
    real = chars._read_one

    def counted(path, *args, **kw):
        reads.append(str(path))
        return real(path, *args, **kw)
    monkeypatch.setattr(chars, '_read_one', counted)

    bench = board.get('/api/floor').get_json()['bench']

    assert len(reads) == len(set(reads)) == 5
    assert sorted((c['scope'], c['name']) for c in bench) == [
        ('global', 'ash'), ('global', 'bram'), ('global', 'fenn'),
        ('project', 'ash'), ('project', 'local')]


def test_default_character_list_still_has_both_pools(board, tmp_path):
    both = chars.list_characters(project_path=str(tmp_path / 'p4'), project_id='p4')
    assert [(c['scope'], c['name'], c.get('shadowed_by_project', False)) for c in both] == [
        ('project', 'ash', False), ('global', 'ash', True),
        ('global', 'bram', False), ('global', 'fenn', False)]


def test_idle_project_folder_is_resolved_once(tmp_path, monkeypatch):
    store = store_mod.TestRunStore(tmp_path / 'data')
    checks: list[Path] = []
    real = store_mod.path_is_within

    def counted(path, base):
        checks.append(path)
        return real(path, base)
    monkeypatch.setattr(store_mod, 'path_is_within', counted)

    for _ in range(5):
        assert store.runtime_active_snapshots('a') == []
        assert store.runtime_active_snapshots('b') == []
    assert len(checks) == 2


def test_folder_that_escapes_the_root_is_never_remembered(tmp_path, monkeypatch):
    store = store_mod.TestRunStore(tmp_path / 'data')
    monkeypatch.setattr(store_mod, 'path_is_within', lambda path, base: False)
    for _ in range(2):
        with pytest.raises(store_mod.StoreError, match='escapes'):
            store.runtime_active_snapshots('a')
