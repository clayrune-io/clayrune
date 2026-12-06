"""MC-1195: project, filesystem and system gates on the registered app."""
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
