"""Desktop app project names in the import list, against fake app state."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from mc.blueprints import project_routes
from mc.codex_app_projects import read_app_projects
from tests.test_codex_projects_scan import _rollout, homes  # noqa: F401
from tests.test_project_routes import client  # noqa: F401


def _local(*projects):
    return {f'id-{i}': {'id': f'id-{i}', 'name': name, 'rootPaths': [str(p) for p in roots],
                        'updatedAt': 1_800_000_000_000}
            for i, (name, *roots) in enumerate(projects)}


def _sidebar(*names, pinned=()):
    return {'account': {'pinnedProjects': [{'id': n, 'name': n} for n in pinned],
                        'projects': [{'id': n, 'name': n} for n in names]}}


def _database(codex_dir, *rows):
    codex_dir.mkdir(parents=True, exist_ok=True)
    path = codex_dir / '.codex-global-state.sqlite'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE settings (owner TEXT, key TEXT, value TEXT)')
        db.executemany('INSERT INTO settings VALUES (?, ?, ?)',
                       [(f'owner-{i}', key, json.dumps(value)) for i, (key, value) in enumerate(rows)])
        db.commit()
    return path


def _register(client, project_id, name, path):
    (client.data_dir / f'{project_id}.json').write_text(
        json.dumps({'id': project_id, 'name': name, 'project_path': str(path)}), encoding='utf-8')


def test_import_list_uses_app_names_and_explains_the_rest(client, homes, tmp_path):
    used, unused, taken = (tmp_path / n for n in ('orchard-app', 'field-notes', 'lantern'))
    for folder in (used, unused, taken):
        folder.mkdir()
    _register(client, 'lantern_press', 'Lantern Press', taken)
    _rollout(homes.codex, used, sid='used')
    _database(homes.home / '.codex',
              ('local-projects', _local(('Orchard Club', used, tmp_path / 'also-reads'), ('Field Notes', unused),
                                        ('Lantern', taken), ('Everything', homes.home), ('Gone', tmp_path / 'gone'))),
              ('chatgpt-sidebar-state-v2', _sidebar('Garden planner', 'Pinned plan', pinned=['Pinned plan'])))

    body = client.get('/api/claude-import/scan').get_json()
    rows = {row['name']: row for row in body['candidates']}
    assert set(rows) == {'Orchard Club', 'Field Notes'}
    assert (rows['Orchard Club']['path'], rows['Orchard Club']['session_count']) == (str(used), 1)
    assert (rows['Field Notes']['sources'], rows['Field Notes']['session_count']) == (['codex'], 0)
    assert sorted((p['name'], p['reason']) for p in body['app_projects']) == [
        ('Everything', 'home_or_root'), ('Garden planner', 'chatgpt_account'), ('Gone', 'missing'),
        ('Lantern', 'registered'), ('Pinned plan', 'chatgpt_account')]
    [registered] = [p for p in body['app_projects'] if p['reason'] == 'registered']
    assert registered['clayrune_name'] == 'Lantern Press'
    assert registered['clayrune_id'] == 'lantern_press'


def test_clayrunes_own_folder_is_reported_as_already_added(client, homes):
    _register(client, 'clayrune', 'Clayrune', project_routes._APP_DIR)
    _database(homes.home / '.codex', ('local-projects', _local(('My tool', project_routes._APP_DIR))))
    [row] = client.get('/api/claude-import/scan').get_json()['app_projects']
    assert (row['reason'], row['clayrune_name']) == ('registered', 'Clayrune')


def test_reads_uncheckpointed_changes_without_touching_the_codex_folder(tmp_path):
    codex = tmp_path / '.codex'
    path = _database(codex)

    def files():
        return {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in codex.iterdir()}

    with closing(sqlite3.connect(path)) as app:  # the running app
        app.execute('PRAGMA journal_mode=WAL')
        app.execute('INSERT INTO settings VALUES (?, ?, ?)',
                    ('owner', 'local-projects', json.dumps(_local(('Orchard Club', tmp_path)))))
        app.commit()
        before = files()
        assert '.codex-global-state.sqlite-wal' in before
        assert [p.name for p in read_app_projects(codex).local] == ['Orchard Club']
        assert files() == before


def test_newer_sidebar_key_replaces_the_older_list(tmp_path):
    _database(tmp_path, ('chatgpt-sidebar-state-v1', _sidebar('Old')), ('chatgpt-sidebar-state-v2', _sidebar('New')))
    assert read_app_projects(tmp_path).account == ['New']


def test_older_app_keeps_its_projects_in_json(tmp_path):
    (tmp_path / '.codex-global-state.json').write_text(
        json.dumps({'local-projects': _local(('Orchard Club', tmp_path))}), encoding='utf-8')
    assert [p.name for p in read_app_projects(tmp_path).local] == ['Orchard Club']


@pytest.mark.parametrize('value', [
    [], {'x': 1}, {'x': {'name': 3, 'rootPaths': ['a']}}, {'x': {'name': 'A', 'rootPaths': []}},
    {'x': {'name': 'A', 'rootPaths': ['relative']}},
])
def test_unexpected_app_records_are_ignored(tmp_path, value):
    _database(tmp_path, ('local-projects', value), ('chatgpt-sidebar-state-v2', [value]))
    apps = read_app_projects(tmp_path)
    assert apps.local == [] and apps.account == []


def test_unreadable_app_state_keeps_the_folder_names(client, homes, tmp_path):
    folder = tmp_path / 'orchard-app'
    folder.mkdir()
    _rollout(homes.codex, folder, sid='used')
    (homes.home / '.codex' / '.codex-global-state.sqlite').write_bytes(b'not a database')
    body = client.get('/api/claude-import/scan').get_json()
    assert body['ok'] and [row['name'] for row in body['candidates']] == ['orchard-app']
    assert body['app_projects'] == []
