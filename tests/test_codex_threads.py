"""A Codex chat that was moved into a project belongs to that project (MC-1319)."""
from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing

import pytest

from mc import agent_runtime, codex_project_catalog, codex_projects_scan, codex_threads
from mc.agent_timeline import Timeline
from mc.codex_project_catalog import read_catalog
from mc.project_import_about import short_title
from mc.project_import_scan import FolderFilters, folder_key
from tests.test_claude_projects_scan import _transcript
from tests.test_codex_projects_scan import _rollout, homes  # noqa: F401
from tests.test_desktop_app_projects import _database, _local, _register
from tests.test_project_routes import client  # noqa: F401


@pytest.fixture(autouse=True)
def fresh_caches():
    caches = (agent_runtime._CODEX_META_CACHE, agent_runtime._CODEX_ROW_CACHE)
    for cache in caches:
        cache.clear()
    yield
    for cache in caches:
        cache.clear()


def _threads(codex_dir, *rows, name='state_5.sqlite'):
    codex_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(codex_dir / name)) as db:
        db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, name TEXT, title TEXT, first_user_message TEXT)')
        db.executemany('INSERT INTO threads VALUES (?, ?, ?, ?, ?)', rows)
        db.commit()


@pytest.fixture
def moved(homes, tmp_path):
    """One chat left in the folder the app made for it, its fork moved into a project."""
    chat = homes.home / 'Documents' / 'Codex' / '2026-11-09' / 'i-x20-2'
    project = tmp_path / 'workshop'
    for folder in (chat, project):
        folder.mkdir(parents=True)
    (chat / 'part.stl').write_text('solid', encoding='utf-8')
    _rollout(homes.codex, chat, sid='first', originator='Codex Desktop')
    _rollout(homes.codex, chat, sid='fork', originator='Codex Desktop', timestamp=1_800_000_500)
    _rollout(homes.codex, project, sid='review', source={'subagent': {'other': 'guardian'}}, timestamp=1_800_000_900)
    _threads(homes.codex.parent,
             ('first', f'\\\\?\\{chat}', 'Build a mouse bridge', 'long prompt', 'long prompt'),
             ('fork', f'\\\\?\\{project}', None, '', 'the keyboard I have is old'),
             ('review', str(project), None, 'Guardian review', ''))
    return chat, project


@pytest.mark.parametrize('registered', [False, True])
def test_moved_chat_is_explained_and_counted_where_it_went(client, homes, moved, registered):
    chat, project = moved
    _database(homes.codex.parent, ('local-projects', _local(('Workshop things', project))))
    if registered:
        _register(client, 'shed', 'The Shed', project)
    body = client.get('/api/claude-import/scan').get_json()
    if registered:
        assert body['candidates'] == []
    else:
        [row] = body['candidates']
        assert (row['name'], row['session_count'], row['about'], row['single_chat']) == (
            'Workshop things', 1, 'the keyboard I have is old', False)
    assert {'name': 'Build a mouse bridge', 'path': str(chat), 'reason': 'continued',
            'into': 'The Shed' if registered else 'Workshop things'} in body['app_projects']


def test_chat_folder_gets_its_title_when_it_must_be_listed(client, homes, moved):
    chat, project = moved
    _transcript(homes.claude, chat)
    body = client.get('/api/claude-import/scan').get_json()
    assert {row['name'] for row in body['candidates']} == {'workshop', 'Build a mouse bridge'}
    assert not [p for p in body['app_projects'] if p['reason'] == 'continued']


def test_unmoved_chat_folder_is_named_by_its_chat(client, homes):
    chat = homes.home / 'Documents' / 'Codex' / '2026-09-07' / 'ca'
    chat.mkdir(parents=True)
    (chat / 'story.md').write_text('x', encoding='utf-8')
    _rollout(homes.codex, chat, sid='only', originator='Codex Desktop')
    _threads(homes.codex.parent, ('only', str(chat), 'Rewrite the story', '', ''))
    [row] = client.get('/api/claude-import/scan').get_json()['candidates']
    assert (row['name'], row['id'], row['about'], row['single_chat']) == ('Rewrite the story', 'rewrite_the_story', '', True)


def test_chat_list_shows_a_moved_chat_in_its_project(homes, moved):
    chat, project = moved
    runtime = agent_runtime.get_runtime('codex')
    assert {row['session_id'] for row in runtime.list_sessions(str(project), limit=9)} == {'fork'}
    assert runtime.transcript_path(str(project), 'fork') is not None
    assert runtime.transcript_path(str(project), 'first') is None
    assert runtime.transcript_path(str(chat), 'fork') is not None  # an older link still opens
    assert not agent_runtime.codex_chat_in_project(str(chat), 'fork', str(homes.home))


def test_an_agent_worktree_chat_belongs_to_its_project_only(homes, tmp_path):
    project, other = tmp_path / 'workshop', tmp_path / 'other'
    tree = project / '.clayrune' / 'agents' / 'a1b2c3'
    nested = tree / 'docs'
    for folder in (nested, other):
        folder.mkdir(parents=True)
    _rollout(homes.codex, tree, sid='run')
    _rollout(homes.codex, nested, sid='nested')
    runtime, timeline = agent_runtime.get_runtime('codex'), Timeline()
    assert runtime.transcript_path(str(project), 'run') is not None
    assert timeline.source(str(project), 'codex', 'run') is not None
    for folder, sid in ((other, 'run'), (project, 'nested')):
        assert runtime.transcript_path(str(folder), sid) is None
        assert timeline.source(str(folder), 'codex', sid) is None


def test_reading_threads_writes_nothing_and_survives_odd_databases(tmp_path):
    codex = tmp_path / '.codex'
    assert read_catalog(codex).threads == {}
    _threads(codex, ('old', '/old', 'Old', '', ''))
    _threads(codex, ('new', '/new', 'New', '', ''), name='state_12.sqlite')
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in codex.iterdir()}
    assert {k: t.title for k, t in read_catalog(codex).threads.items()} == {'new': 'New'}
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in codex.iterdir()} == before
    (codex / 'state_13.sqlite').write_bytes(b'not a database at all')
    assert read_catalog(codex).threads == {}
    with closing(sqlite3.connect(codex / 'state_14.sqlite')) as db:
        db.execute('CREATE TABLE threads (id TEXT, cwd TEXT)')
        db.execute("INSERT INTO threads VALUES ('bare', '/bare')")
        db.commit()
    assert read_catalog(codex).threads == {'bare': codex_threads.CodexThread('/bare', '')}


def test_list_lookup_and_import_do_not_copy_thread_database(client, homes, moved, monkeypatch):
    chat, project = moved
    copyfile = shutil.copyfile

    def copy(source, dest, **kwargs):
        assert not source.name.startswith('state_5.sqlite')
        return copyfile(source, dest, **kwargs)

    monkeypatch.setattr(shutil, 'copyfile', copy)
    runtime = agent_runtime.get_runtime('codex')
    assert [row['session_id'] for row in runtime.list_sessions(str(project))] == ['fork']
    assert agent_runtime.codex_chat_in_project(str(chat), 'fork', str(project))
    [candidate] = client.get('/api/claude-import/scan').get_json()['candidates']
    assert candidate['session_count'] == 1


def test_catalog_limits_bulk_reads_while_wal_changes(tmp_path, monkeypatch):
    now = 100.0
    monkeypatch.setattr(codex_project_catalog, 'monotonic', lambda: now)
    reads = []
    original = codex_project_catalog.read_thread_database

    def read(database, report, *, thread_id=None):
        reads.append(thread_id)
        return original(database, report, thread_id=thread_id)

    monkeypatch.setattr(codex_project_catalog, 'read_thread_database', read)
    database = tmp_path / 'state_5.sqlite'
    wal = tmp_path / 'state_5.sqlite-wal'
    with closing(sqlite3.connect(database)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, name TEXT)')
        db.execute("INSERT INTO threads VALUES ('a', '/first', 'Original')")
        db.commit()
        first_mtime = database.stat().st_mtime_ns
        assert read_catalog(tmp_path).threads['a'].title == 'Original'
        for now in (101.0, 130.0, 159.0):
            size = wal.stat().st_size
            db.execute("UPDATE threads SET name=?, cwd='/second' WHERE id='a'", (str(now),))
            db.commit()
            assert wal.stat().st_size > size
            assert database.stat().st_mtime_ns == first_mtime
            assert read_catalog(tmp_path).threads['a'].title == 'Original'
        assert reads == [None]
        now = 160.0
        refreshed = read_catalog(tmp_path).threads['a']
        assert (refreshed.title, refreshed.cwd) == ('159.0', '/second')
        assert reads == [None, None]


def test_new_rollout_looks_up_only_its_missing_thread(homes, moved, monkeypatch):
    chat, project = moved
    now = 100.0
    monkeypatch.setattr(codex_project_catalog, 'monotonic', lambda: now)
    monkeypatch.setattr(codex_project_catalog, 'time', lambda: 1_800_001_000)
    reads = []
    original = codex_project_catalog.read_thread_database

    def read(database, report, *, thread_id=None):
        reads.append(thread_id)
        return original(database, report, thread_id=thread_id)

    monkeypatch.setattr(codex_project_catalog, 'read_thread_database', read)
    catalog = read_catalog(homes.codex.parent)
    assert catalog.thread_for('old-unindexed', 1_800_000_000) is None
    rollout = _rollout(homes.codex, chat, sid='fresh', timestamp=1_800_001_005)
    assert not agent_runtime.codex_chat_in_project(str(chat), 'fresh', str(project), rollout=rollout)
    assert not agent_runtime.codex_chat_in_project(str(chat), 'fresh', str(project), rollout=rollout)
    assert reads == [None, 'fresh']

    database = homes.codex.parent / 'state_5.sqlite'
    with closing(sqlite3.connect(database)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute("INSERT INTO threads VALUES ('fresh', ?, 'New chat', '', '')", (str(project),))
        db.commit()
        now += 2
        runtime = agent_runtime.get_runtime('codex')
        assert [row['session_id'] for row in runtime.list_sessions(str(project))] == ['fresh', 'fork']
        assert agent_runtime.codex_chat_in_project(str(chat), 'fresh', str(project), rollout=rollout)
        scan = codex_projects_scan.scan_history(FolderFilters(), codex_home=homes.codex)
        assert scan.folders[folder_key(str(project))].session_count == 2
        assert reads == [None, 'fresh', 'fresh']


@pytest.mark.parametrize('generic', ['home', 'temp', 'drive'])
def test_generic_second_root_requires_assignment(client, homes, tmp_path, generic):
    project = tmp_path / 'workshop'
    project.mkdir()
    root = {'home': homes.home, 'temp': homes.temp, 'drive': homes.home.anchor}[generic]
    local = _local(('Workshop', project))
    local['id-0']['rootPaths'].append(str(root))
    # The app's separate project for the generic folder has been removed.
    assignments = {'assigned': {'projectId': 'id-0', 'projectKind': 'local'}}
    _database(homes.codex.parent, ('local-projects', local), ('thread-project-assignments', assignments))
    for thread in ('assigned', 'loose'):
        _rollout(homes.codex, root, sid=thread)
    _threads(homes.codex.parent, ('assigned', str(root), 'Assigned', '', ''),
             ('loose', str(root), 'Loose', '', ''))

    runtime = agent_runtime.get_runtime('codex')
    assert [row['session_id'] for row in runtime.list_sessions(str(project))] == ['assigned']
    assert agent_runtime.codex_chat_in_project(str(root), 'assigned', str(project))
    assert not agent_runtime.codex_chat_in_project(str(root), 'loose', str(project))
    [candidate] = client.get('/api/claude-import/scan').get_json()['candidates']
    assert (candidate['name'], candidate['session_count']) == ('Workshop', 1)


@pytest.mark.parametrize(('text', 'title'), [
    ('[Now 2026-12-24 08:53 PST]\n\nplease  summarize\nthis', 'please summarize this'),
    ('# Files mentioned by the user:\n\n## a.png: C:/a.png\n\n## My request for Codex:\nfix the charger', 'fix the charger'),
    ('# Files mentioned by the user:\n\n## a.png', ''),
    ('<command-message>x</command-message>\n<command-name>/x</command-name> look at this', 'look at this'),
    ('=== Prior conversation, started on claude', ''),
    ('review this\n\n[Attachment: C:\\a\\b.pdf]', 'review this'),
    ('word ' * 40, ' '.join(['word'] * 18) + '\u2026'),
    (None, ''),
])
def test_short_title(text, title):
    assert short_title(text) == title
