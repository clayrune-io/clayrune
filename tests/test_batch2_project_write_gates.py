"""MC-1195: project, filesystem and system gates on the registered app."""
import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

ORIGIN = {'Origin': 'http://localhost:5199'}
PASSCODE = 'batch-2-test-passcode'


@pytest.fixture
def app(monkeypatch, tmp_path):
    import server
    from mc.blueprints import local_auth

    monkeypatch.setitem(server.app.config, 'TESTING', True)
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    local_auth._local_auth_set_passcode(PASSCODE)
    return server.app


def check_callers(app, monkeypatch, method, url, body, *, passcode=False, human_status=200,
                  unattended_error='human_only'):
    from mc import caller_attribution, state

    client = app.test_client()
    proven_body = {**body, 'passcode': PASSCODE} if passcode else body
    request_scope = {'method': method, 'base_url': ORIGIN['Origin']}
    with monkeypatch.context() as mp:
        mp.setattr(caller_attribution, 'attribute_caller', lambda *_:
                   caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'test-agent'))
        response = client.open(url, json=proven_body, headers=ORIGIN, **request_scope)
        assert (response.status_code, response.json.get('error')) == (403, 'human_only')
    with monkeypatch.context() as mp:
        mp.setitem(state.agent_sessions, 'test-schedule',
                   {'status': 'running', 'trigger_type': 'schedule'})
        response = client.open(url, json=proven_body, **request_scope)
        assert (response.status_code, response.json.get('error')) == (403, unattended_error)
    if passcode:
        response = client.open(url, json=body, headers=ORIGIN, **request_scope)
        assert (response.status_code, response.json['error']) == (403, 'bad_passcode')
    response = client.open(url, json=proven_body, headers=ORIGIN, **request_scope)
    assert response.status_code == human_status, response.json
    return response.json


@pytest.mark.parametrize('suffix, service, operation', [
    ('github/sync', '_gh_sync', 'sync_project'),
    ('github/disconnect', None, 'mutate_project'),
    ('code-sync/sync', '_proj_sync', 'sync_now'),
    ('code-sync/disable', '_proj_sync', 'disable'),
])
def test_external_sync_gates(app, monkeypatch, suffix, service, operation):
    from mc.blueprints import project_routes

    monkeypatch.setattr(project_routes, 'load_project', lambda _: {'id': 'fixture'})
    spy = Mock(return_value=(True, 'fixture') if service else True)
    target = getattr(project_routes, service) if service else project_routes
    monkeypatch.setattr(target, operation, spy)
    check_callers(app, monkeypatch, 'POST', f'/api/project/fixture/{suffix}', {})
    spy.assert_called_once()


@pytest.fixture
def project_record(monkeypatch, tmp_path):
    from threading import RLock
    from types import SimpleNamespace

    from mc import state
    from mc.blueprints import project_routes

    projects = tmp_path / 'projects'
    projects.mkdir()
    monkeypatch.setattr(project_routes, 'DATA_DIR', projects)
    monkeypatch.setattr(project_routes, 'get_manager', lambda _: SimpleNamespace(lock=RLock()))
    monkeypatch.setattr(project_routes, '_runtime_lifecycle_service', None)
    monkeypatch.setattr(project_routes._role_writes, '_schedules', lambda: [])
    monkeypatch.setitem(state.CONFIG, 'auto_workspace_base', str(tmp_path / 'workspace'))
    record = projects / 'fixture.json'
    record.write_text('{"id":"fixture","name":"Original","backlog":[]}', encoding='utf-8')
    return record


@pytest.mark.parametrize('field,value', [
    ('project_path', ''), ('workspace_path', ''), ('provider', 'codex'), ('provider_overrides', {}),
    ('agent_model', ''), ('agent_effort', ''), ('default_character', 'global:builder'),
    ('enabled_mcp_servers', []), ('enabled_skills', []), ('enabled_tools', []),
    ('github_repo', 'owner/repo'), ('code_sync_enabled', False), ('remote_target', None),
    ('app_url', ''), ('roster', []), ('social_queue', []), ('distiller_mode', 'off'),
])
def test_project_edit_gates_fields_before_saving(app, monkeypatch, project_record, field, value):
    from mc import caller_attribution, provider_preferences

    monkeypatch.setattr(provider_preferences, 'BACKUP_ROOT', project_record.parent.parent / 'backups')
    client = app.test_client()
    url = '/api/project/fixture'
    body = {field: value, 'name': 'Dashboard edit'}
    before = project_record.read_bytes()
    with monkeypatch.context() as mp:
        mp.setattr(caller_attribution, 'attribute_caller', lambda *_:
                   caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'test-agent'))
        response = client.post(url, json=body, headers=ORIGIN)
        assert (response.status_code, response.json['error']) == (403, 'human_only')
        assert project_record.read_bytes() == before
    response = client.post(url, json=body, headers=ORIGIN)
    assert response.status_code == 200, response.json
    saved = json.loads(project_record.read_bytes())
    assert saved['name'] == 'Dashboard edit'
    assert saved[field] == value


def test_project_edit_keeps_metadata_open(app, monkeypatch, project_record):
    from mc import caller_attribution, state

    monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *_:
                        caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'test-agent'))
    monkeypatch.setitem(state.agent_sessions, 'test-schedule',
                        {'status': 'running', 'trigger_type': 'schedule'})
    response = app.test_client().post('/api/project/fixture', json={
        'name': 'Agent progress', 'description': 'Project details', 'log_msg': 'Checkpoint',
    })
    assert response.status_code == 200, response.json
    saved = json.loads(project_record.read_bytes())
    assert (saved['name'], saved['description']) == ('Agent progress', 'Project details')
    assert saved['activity_log'][0]['msg'] == 'Checkpoint'


def test_project_creation_with_metadata_only_is_human(app, monkeypatch, project_record):
    from mc import caller_attribution, state
    from mc.blueprints import project_routes

    install_fence = Mock()
    monkeypatch.setattr(project_routes._steward_core, 'install_fence_to_project', install_fence)
    client = app.test_client()
    url = '/api/project/new_fixture'
    body = {'name': 'New project'}
    record = project_record.with_name('new_fixture.json')
    workspace = project_record.parent.parent / 'workspace' / 'new_fixture'
    with monkeypatch.context() as mp:
        mp.setattr(caller_attribution, 'attribute_caller', lambda *_:
                   caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'test-agent'))
        response = client.post(url, json=body, headers=ORIGIN)
        assert (response.status_code, response.json['error']) == (403, 'human_only')
    with monkeypatch.context() as mp:
        mp.setitem(state.agent_sessions, 'test-schedule',
                   {'status': 'running', 'trigger_type': 'schedule'})
        for path, payload in [(url, body), ('/api/project/fixture', {'provider': 'codex'})]:
            response = client.post(path, json=payload)
            assert (response.status_code, response.json['error']) == (403, 'human_only')
    assert not record.exists()
    assert not workspace.exists()
    install_fence.assert_not_called()
    response = client.post(url, json=body, headers=ORIGIN)
    assert response.status_code == 200, response.json
    assert record.is_file()
    assert workspace.is_dir()
    install_fence.assert_called_once_with(str(workspace))


def test_project_memory_gate(app, monkeypatch, tmp_path):
    from mc.blueprints import project_routes

    monkeypatch.setattr(project_routes, 'load_project', lambda _: {'id': 'fixture'})
    path = tmp_path / 'MEMORY.md'
    spy = Mock(return_value=path)
    monkeypatch.setattr(project_routes, '_get_memory_path', spy)
    check_callers(app, monkeypatch, 'PUT', '/api/project/fixture/memory', {'content': 'fixture'})
    spy.assert_called_once()
    assert path.read_text(encoding='utf-8') == 'fixture'


def test_clean_update_gate(app, monkeypatch, tmp_path):
    from mc.blueprints import system_routes

    (tmp_path / '.git').mkdir()
    monkeypatch.setattr(system_routes, '_APP_DIR', tmp_path)
    git = Mock(return_value=(0, ''))
    monkeypatch.setattr(system_routes, '_git', git)
    monkeypatch.setattr(system_routes.update_requirements, 'start_background_sync', Mock(return_value={}))
    check_callers(app, monkeypatch, 'POST', '/api/system/update', {})
    assert sum(call.args[0][0] == 'pull' for call in git.call_args_list) == 1


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('root_name', ['uploads_dir', 'backup_dir', 'incoming_dir'])
def test_backup_import_gate(app, monkeypatch, tmp_path, apply, root_name):
    from mc.blueprints import backup_routes

    roots = {name: tmp_path / name for name in ('uploads_dir', 'backup_dir', 'incoming_dir')}
    monkeypatch.setattr(backup_routes._backup, '_paths', lambda: roots)
    archive = roots[root_name] / 'project.crbackup'
    archive.parent.mkdir()
    archive.touch()
    spy = Mock(return_value={'status': 'fixture'})
    operation = 'import_project' if apply else 'import_dry_run'
    monkeypatch.setattr(backup_routes._backup, operation, spy)
    monkeypatch.setattr(backup_routes._memory_snapshot, 'restoring', lambda _: nullcontext())
    monkeypatch.setattr(backup_routes._off_record_repair, 'after_restore', Mock())
    body = {'path': str(archive), 'apply': apply}
    check_callers(app, monkeypatch, 'POST', '/api/backup/import', body, passcode=apply)
    spy.assert_called_once()
    assert spy.call_args.args[0] == archive.resolve()


def test_backup_import_checks_resolved_path_before_opening(app, monkeypatch, tmp_path):
    from mc.blueprints import backup_routes

    roots = {name: tmp_path / name for name in ('uploads_dir', 'backup_dir', 'incoming_dir')}
    monkeypatch.setattr(backup_routes._backup, '_paths', lambda: roots)
    allowed = roots['backup_dir']
    allowed.mkdir()
    outside = tmp_path / 'outside.crbackup'
    outside.touch()
    spy = Mock(return_value={})
    monkeypatch.setattr(backup_routes._backup, 'import_dry_run', spy)
    paths = [outside, allowed / '..' / outside.name]
    link = allowed / 'link.crbackup'
    try:
        link.symlink_to(outside)
    except OSError:
        # Windows can disallow symlink creation on unprivileged test runners.
        pass
    else:
        paths.append(link)
    for path in paths:
        response = app.test_client().post('/api/backup/import',
                                          json={'path': str(path)}, headers=ORIGIN)
        assert (response.status_code, response.json['error']) == (400, 'archive_path_not_allowed')
    spy.assert_not_called()


def test_directory_picker_gate(app, monkeypatch, tmp_path):
    (tmp_path / 'visible').mkdir()
    result = check_callers(app, monkeypatch, 'POST', '/api/list-directory', {'path': str(tmp_path)})
    assert result['dirs'] == ['visible']
