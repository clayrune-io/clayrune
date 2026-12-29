"""The shared project importer against fake homes and projects."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from mc import agent_runtime, claude_projects_scan, codex_projects_scan, project_import_scan, state
from mc.engine_selection import resolve_provider
from tests.test_claude_projects_scan import _transcript
from tests.test_codex_zst_rollouts import _zstd_compress
from tests.test_project_routes import HUMAN, client  # noqa: F401


@pytest.fixture
def homes(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    home.mkdir()
    claude = home / '.claude' / 'projects'
    codex = home / '.codex' / 'sessions'
    temp = tmp_path / 'system-temp'
    temp.mkdir()
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: home))
    monkeypatch.setattr(claude_projects_scan, 'default_claude_home', lambda: claude)
    monkeypatch.setattr(agent_runtime, '_CODEX_HOME', codex)
    monkeypatch.setattr(project_import_scan, 'gettempdir', lambda: str(temp))
    return SimpleNamespace(home=home, claude=claude, codex=codex, temp=temp)


def _rollout(root, cwd, *, sid, originator='codex-tui', source='cli',
             compressed=False, timestamp=1_800_000_000):
    day = root / '2026' / '12' / '29'
    day.mkdir(parents=True, exist_ok=True)
    path = day / f'rollout-2026-12-29T10-00-00-{sid}.jsonl'
    body = json.dumps({'type': 'session_meta', 'payload': {
        'cwd': str(cwd), 'id': sid, 'originator': originator, 'source': source,
    }}) + '\n'
    if compressed:
        path = path.with_suffix('.jsonl.zst')
        path.write_bytes(_zstd_compress(body.encode('utf-8')))
    else:
        path.write_text(body, encoding='utf-8')
    os.utime(path, (timestamp, timestamp))
    return path


def _scan(homes, **filters):
    history = codex_projects_scan.scan_history(project_import_scan.FolderFilters(**filters),
                                               codex_home=homes.codex)
    return project_import_scan.scan_result([history], [])


def test_filters_codex_folders_by_shared_and_codex_specific_rules(homes, tmp_path):
    install = tmp_path / 'install'
    folders = {
        'missing': tmp_path / 'gone',
        'registered': tmp_path / 'registered',
        'worktree': tmp_path / 'repo' / '.clayrune' / 'agents' / 'abc' / 'child',
        'install_dir': install / 'inside',
        'home_or_root': homes.home,
        'temp': homes.temp / 'scratch',
        'codex_exec': tmp_path / 'script-only',
        'keep': tmp_path / 'interactive',
    }
    for reason, folder in folders.items():
        if reason != 'missing':
            folder.mkdir(parents=True, exist_ok=True)
        originator = 'codex_exec' if reason == 'codex_exec' else 'codex-tui'
        _rollout(homes.codex, folder, sid=reason, originator=originator)
    _rollout(homes.codex, Path(homes.home.anchor), sid='root')
    _rollout(homes.codex, folders['codex_exec'], sid='second-script', originator='codex_exec')
    _rollout(homes.codex, folders['keep'], sid='mixed-script', originator='codex_exec')
    _rollout(homes.codex, 'relative', sid='relative')

    result = _scan(homes, registered_paths=[str(folders['registered'])], app_dir=install)
    assert result['skipped'] == {
        'missing': 1, 'registered': 1, 'worktree': 1, 'install_dir': 1,
        'home_or_root': 2, 'temp': 1, 'codex_exec': 1, 'no_cwd': 1,
        'clayrune_data': 0, 'claude_working': 0, 'system_dir': 0, 'codex_empty_chat': 0,
    }
    [candidate] = result['candidates']
    assert candidate['path'] == str(folders['keep'])
    assert candidate['sources'] == ['codex']
    assert candidate['session_count'] == 2
    assert any(c['path'] == str(folders['install_dir'])
               for c in _scan(homes, app_dir=install, allow_install_dir=True)['candidates'])


def test_reads_plain_and_compressed_rollouts_without_writing_to_codex(homes, tmp_path):
    plain, compressed = tmp_path / 'tui', tmp_path / 'desktop'
    plain.mkdir()
    compressed.mkdir()
    _rollout(homes.codex, plain, sid='one')
    _rollout(homes.codex, compressed, sid='one', compressed=True)
    _rollout(homes.codex, compressed, sid='two', compressed=True, originator='Codex Desktop',
             source='vscode', timestamp=1_800_000_100)
    state_file = homes.codex.parent / 'state_5.sqlite'
    state_file.write_bytes(b'private store is unused')
    bad = _rollout(homes.codex, plain, sid='bad')
    bad.write_text('broken\n', encoding='utf-8')
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns)
              for p in homes.codex.parent.rglob('*') if p.is_file()}

    result = _scan(homes)
    assert [(c['name'], c['session_count']) for c in result['candidates']] == [('desktop', 1), ('tui', 1)]
    assert result['skipped']['no_cwd'] == 1
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in homes.codex.parent.rglob('*') if p.is_file()} == before


def test_missing_codex_home_is_empty(homes):
    result = _scan(homes)
    assert result['candidates'] == [] and result['total'] == 0
    assert not any(result['skipped'].values())


def test_only_empty_dated_codex_chat_folders_are_skipped(homes, monkeypatch):
    codex = homes.home / 'Documents' / 'Codex'
    dated = codex / '2026-12-29'
    empty, skeleton = dated / 'empty', dated / 'skeleton'
    work, unreadable = dated / 'work', dated / 'unreadable'
    nested_work, repo, unreadable_output = dated / 'nested-work', dated / 'repo', dated / 'unreadable-output'
    kept = [work, nested_work, repo, unreadable, unreadable_output,
            codex, codex / 'project', codex / 'notes' / 'draft']
    for sid, cwd in enumerate([empty, skeleton, *kept]):
        cwd.mkdir(parents=True, exist_ok=True)
        _rollout(homes.codex, cwd, sid=f'chat-{sid}', originator='Codex Desktop')
    _rollout(homes.codex, empty, sid='repeat-empty', originator='Codex Desktop')
    (skeleton / 'work').mkdir()
    (skeleton / 'outputs').mkdir()
    (work / 'work.txt').write_text('project data', encoding='utf-8')
    (nested_work / 'work').mkdir()
    (nested_work / 'work' / 'work.txt').write_text('project data', encoding='utf-8')
    (repo / '.git').mkdir()
    (repo / '.git' / 'HEAD').write_text('repo data', encoding='utf-8')
    (unreadable_output / 'outputs').mkdir()

    @contextmanager
    def scandir(path):
        path = Path(path)
        if path in (unreadable, unreadable_output / 'outputs'):
            raise PermissionError('unreadable chat folder')
        assert path in (empty, skeleton, skeleton / 'work', skeleton / 'outputs', work,
                        nested_work, nested_work / 'work', repo, unreadable_output), path
        with os.scandir(path) as entries:
            if path == work:
                def first_file_only():
                    yield next(entries)
                    pytest.fail('the scan must stop at the first file')

                yield first_file_only()
            else:
                yield entries

    monkeypatch.setattr(codex_projects_scan, 'os', SimpleNamespace(path=os.path, scandir=scandir))
    result = _scan(homes)
    assert {row['path'] for row in result['candidates']} == {str(path) for path in kept}
    assert result['skipped']['codex_empty_chat'] == 2


@pytest.mark.parametrize(('platform', 'set_root'), [('win32', True), ('win32', False), ('linux', True)])
def test_system_root_filter_requires_windows_and_systemroot(homes, monkeypatch, platform, set_root):
    system = homes.home / 'Windows'
    child = system / 'system32'
    keep = homes.home / 'Windows-project'
    for sid, cwd in enumerate([system, child, keep]):
        cwd.mkdir(parents=True, exist_ok=True)
        _transcript(homes.claude, cwd)
        _rollout(homes.codex, cwd, sid=f'system-{sid}')
    if set_root:
        monkeypatch.setenv('SystemRoot', str(system))
    else:
        monkeypatch.delenv('SystemRoot', raising=False)
    monkeypatch.setattr(project_import_scan, 'sys', SimpleNamespace(platform=platform))

    filters = project_import_scan.FolderFilters()
    for scanner in (claude_projects_scan, codex_projects_scan):
        result = project_import_scan.scan_result([scanner.scan_history(filters)], [])
        expected = {str(keep)} if platform == 'win32' and set_root else {str(system), str(child), str(keep)}
        assert {row['path'] for row in result['candidates']} == expected
        assert result['skipped']['system_dir'] == 3 - len(expected)


@pytest.mark.parametrize('source', ['claude', 'codex'])
def test_helper_and_app_working_folders_are_filtered_from_both_sources(homes, tmp_path, monkeypatch, source):
    alternate = tmp_path / 'alternate-clayrune'
    monkeypatch.setenv('CLAYRUNE_HOME', str(alternate))
    monkeypatch.setenv('APPDATA', str(homes.home / 'Roaming'))
    app = project_import_scan._claude_app_home(homes.home)
    dropped = [
        homes.home / '.clayrune' / 'transform_cwd', alternate / 'worker',
        homes.temp, homes.temp / 'scratch',
        app / 'scratch-workspaces', app / 'local-agent-mode-sessions' / 'session-7',
    ]
    keep = app / 'my-project'
    for sid, cwd in enumerate([*dropped, keep]):
        cwd.mkdir(parents=True, exist_ok=True)
        if source == 'claude':
            _transcript(homes.claude, cwd)
        else:
            _rollout(homes.codex, cwd, sid=f'session-{sid}')
    filters = project_import_scan.FolderFilters()
    scanner = claude_projects_scan if source == 'claude' else codex_projects_scan
    result = project_import_scan.scan_result([scanner.scan_history(filters)], [])
    assert [c['path'] for c in result['candidates']] == [str(keep)]
    assert [result['skipped'][k] for k in ['clayrune_data', 'temp', 'claude_working']] == [2, 2, 2]


@pytest.mark.parametrize(('platform', 'subpath'), [
    ('win32', 'Roaming/Claude'),
    ('darwin', 'Library/Application Support/Claude'),
    ('linux', '.config/Claude'),
])
def test_claude_app_home_by_platform(tmp_path, monkeypatch, platform, subpath):
    monkeypatch.setenv('APPDATA', str(tmp_path / 'Roaming'))
    with monkeypatch.context() as context:
        context.setattr(project_import_scan.sys, 'platform', platform)
        assert project_import_scan._claude_app_home(tmp_path) == tmp_path / subpath


def test_combines_before_sorting_capping_and_assigning_ids(client, homes, tmp_path, monkeypatch):
    shared = tmp_path / 'same'
    codex = tmp_path / 'other' / 'same'
    claude = tmp_path / 'older'
    for path in (shared, codex, claude):
        path.mkdir(parents=True)
    shared_transcripts = _transcript(homes.claude, shared, sessions=2)
    old_transcripts = _transcript(homes.claude, claude)
    for transcript in (*shared_transcripts.iterdir(), *old_transcripts.iterdir()):
        os.utime(transcript, (1_700_000_000, 1_700_000_000))
    _rollout(homes.codex, shared / '..' / shared.name, sid='shared', timestamp=1_800_000_100)
    _rollout(homes.codex, codex, sid='codex')
    monkeypatch.setattr(project_import_scan, 'MAX_CANDIDATES', 2)

    response = client.get('/api/claude-import/scan')
    assert response.status_code == 200
    body = response.get_json()
    assert body['ok'] and body['errors'] == {}
    assert body['total'] == 3 and body['truncated']
    assert [(c['path'], c['sources'], c['id'], c['session_count']) for c in body['candidates']] == [
        (str(shared), ['claude', 'codex'], 'same', 3),
        (str(codex), ['codex'], 'same_2', 1),
    ]


@pytest.mark.parametrize('broken', ['claude', 'codex', 'both'])
def test_route_keeps_other_source_when_history_cannot_be_opened(client, homes, tmp_path, broken):
    folder = tmp_path / 'keep'
    folder.mkdir()
    if broken in ('claude', 'both'):
        homes.claude.parent.mkdir()
        homes.claude.touch()
    else:
        _transcript(homes.claude, folder)
    if broken in ('codex', 'both'):
        homes.codex.parent.mkdir()
        homes.codex.touch()
    else:
        _rollout(homes.codex, folder, sid='codex')

    response = client.get('/api/claude-import/scan')
    body = response.get_json()
    if broken == 'both':
        assert response.status_code == 500 and not body['ok']
        assert set(body['errors']) == {'claude', 'codex'}
    else:
        assert response.status_code == 200 and body['ok']
        assert set(body['errors']) == {broken}
        [row] = body['candidates']
        assert row['sources'] == ['codex' if broken == 'claude' else 'claude']


def test_codex_only_import_uses_the_normal_create_default(client, homes, tmp_path, monkeypatch):
    work = tmp_path / 'codex-work'
    work.mkdir()
    _rollout(homes.codex, work, sid='codex')
    monkeypatch.setitem(state.CONFIG, 'default_provider', 'codex')
    [row] = client.get('/api/claude-import/scan').get_json()['candidates']
    assert row['sources'] == ['codex']
    response = client.post(f"/api/project/{row['id']}", headers=HUMAN, json={
        'name': row['name'], 'project_path': row['path'], 'status': 'active', 'domain': 'general',
    })
    assert response.status_code == 200, response.get_json()
    project = json.loads((client.data_dir / f"{row['id']}.json").read_text(encoding='utf-8'))
    assert 'provider' not in project
    assert resolve_provider(state.CONFIG, project) == ('codex', 'global')
    assert client.get('/api/claude-import/scan').get_json()['candidates'] == []
