import importlib
import json

import pytest

from mc import claude_account_connectors as account, launch_marker


DRIVE = account.Connector('claude.ai Test Drive', 'connected', 'test-drive', 'https://drive.example/mcp')
MAIL = account.Connector('claude.ai Test Mail', 'needs_sign_in', 'test-mail', 'https://mail.example/mcp')
PROJECT = {'id': 'connector-project', 'enabled_mcp_servers': ['chosen']}
LOCAL = {'mcpServers': {'chosen': {'command': 'selected'}}}
CMD = ['claude', '--strict-mcp-config', '--mcp-config', json.dumps(LOCAL)]


@pytest.fixture(autouse=True)
def cached_inventory(monkeypatch):
    monkeypatch.setattr(account, 'catalogue', lambda binary='': ('ready', (DRIVE, MAIL)))


def servers(argv):
    return json.loads(argv[argv.index('--mcp-config') + 1])['mcpServers']


def test_attended_strict_launch_preserves_local_set_and_native_transport():
    argv = launch_marker.launch_cmd(CMD, 'manual', project=PROJECT)
    assert '--strict-mcp-config' in argv
    assert argv.count('--mcp-config') == 1
    assert servers(argv) == {**LOCAL['mcpServers'], DRIVE.name: DRIVE.launch_config(),
                             MAIL.name: MAIL.launch_config()}
    assert servers(CMD) == LOCAL['mcpServers']


def test_empty_local_list_still_gets_account_connectors_and_honours_off():
    argv = launch_marker.launch_cmd(['claude', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}'],
                                   'manual', project={**PROJECT, 'enabled_mcp_servers': [],
                                                      account.DISABLED_FIELD: [MAIL.name]})
    assert servers(argv) == {DRIVE.name: DRIVE.launch_config()}


@pytest.mark.parametrize('trigger', ['schedule', 'steward', 'night_review', 'backlog_runner',
                                    'dispatch', 'workflow', 'hivemind_worker', None])
def test_unattended_never_uses_the_account_catalogue(trigger, monkeypatch):
    def unexpected(*args):
        pytest.fail('unattended launch queried the account inventory')

    monkeypatch.setattr(account, 'catalogue', unexpected)
    # The connector launch helper is tested independently of the installed fence.
    assert account.launch_args(CMD, trigger, PROJECT) is CMD


def test_legacy_and_incognito_launches_keep_existing_flags():
    inherited = ['claude', '--mcp-config', json.dumps(LOCAL)]
    assert account.launch_args(inherited, 'manual', {'id': PROJECT['id']}) is inherited
    assert account.launch_args(CMD, 'manual', PROJECT, incognito=True) is CMD
    assert account.launch_args(CMD, 'manual', PROJECT, task='[Steward cycle] review') is CMD


def test_cold_or_failed_inventory_keeps_strict_local_selection(monkeypatch):
    monkeypatch.setattr(account, 'catalogue', lambda binary='': ('loading', ()))
    assert account.launch_args(CMD, 'manual', PROJECT) is CMD


def test_unresolved_custom_selection_still_emits_strict_flags(monkeypatch):
    from mc.blueprints import agent_routes

    monkeypatch.setattr(agent_routes, '_resolve_project_mcp_config', lambda project: None)
    flags = agent_routes._build_claude_flags(PROJECT)
    assert '--strict-mcp-config' in flags
    assert servers(flags) == {}


def test_inventory_only_accepts_native_account_transport_and_metadata():
    result = account._parse_status([
        {'name': DRIVE.name, 'status': 'connected', 'config': {**DRIVE.launch_config(), 'headers': {'x': 'private'}}},
        {'name': MAIL.name, 'status': 'needs-auth', 'config': MAIL.launch_config()},
        {'name': 'claude.ai Impostor', 'status': 'connected', 'config': {'type': 'http', 'url': DRIVE.url}},
        {'name': 'local', 'status': 'connected', 'config': DRIVE.launch_config()},
    ])
    assert result == (DRIVE, MAIL)
    assert 'headers' not in result[0].launch_config()


def test_discovery_hint_fits_prompt_budget():
    hint = account.discovery_hint('mission_control', 'codex', 5199)
    assert '/api/project/mission_control/connectors?engine=codex' in hint
    assert len(hint.encode()) < 300
    assert len(account.discovery_hint('é' * 250, 'codex', 5199).encode()) < 300


@pytest.fixture
def client(tmp_data_dir, monkeypatch):
    import server
    from mc.blueprints import agent_routes, project_routes

    importlib.reload(server)
    project_routes.save_project(PROJECT['id'], dict(PROJECT))
    monkeypatch.setattr(agent_routes, '_mcp_server_catalog', lambda project: LOCAL['mcpServers'])
    monkeypatch.setattr('mc.mcp.list_servers', lambda *args: [{'name': 'chosen', 'scope': 'project'}])
    return server.app.test_client(), project_routes


def test_discovery_and_toggle_preserve_local_preferences(client):
    http, projects = client
    base = f'/api/project/{PROJECT["id"]}'
    result = http.get(base + '/connectors?engine=codex').get_json()
    assert result['account_connectors_supported'] is False
    assert 'attended chat' in result['account_connector_help']
    rows = {row['name']: row for row in result['connectors']}
    assert rows['chosen']['source'] == 'project'
    assert rows[DRIVE.name] == {'name': DRIVE.name, 'source': 'claude_account', 'state': 'connected',
                                'enabled': True, 'unattended_enabled': False, 'engines': ['claude'],
                                'configurable': True}
    assert rows[MAIL.name]['state'] == 'needs_sign_in'
    assert MAIL.url not in json.dumps(result)
    turn_off = http.put(base + '/claude-account-connectors', json={'name': DRIVE.name, 'enabled': False})
    assert turn_off.status_code == 200
    project = projects.load_project(PROJECT['id'])
    assert project['enabled_mcp_servers'] == ['chosen']
    assert project[account.DISABLED_FIELD] == [DRIVE.name]
    result = http.get(base + '/connectors?engine=claude').get_json()
    assert result['account_connectors_supported'] is True
    assert next(row for row in result['connectors'] if row['name'] == DRIVE.name)['enabled'] is False
    assert http.put(base + '/mcp-enabled', json={'enabled': ['chosen']}).status_code == 200
    assert projects.load_project(PROJECT['id'])[account.DISABLED_FIELD] == [DRIVE.name]
    turn_on = http.put(base + '/claude-account-connectors', json={'name': DRIVE.name, 'enabled': True})
    assert turn_on.status_code == 200
    assert account.DISABLED_FIELD not in projects.load_project(PROJECT['id'])


def test_gate_and_legacy_loadout_reject_changes(client, monkeypatch):
    http, projects = client
    base = f'/api/project/{PROJECT["id"]}'
    settings = {'name': DRIVE.name, 'enabled': False}
    monkeypatch.setattr('mc.blueprints.mcp_write_gate.is_unattended_caller', lambda: True)
    assert http.put(base + '/claude-account-connectors', json=settings).status_code == 403
    monkeypatch.setattr('mc.blueprints.mcp_write_gate.is_unattended_caller', lambda: False)
    project = projects.load_project(PROJECT['id'])
    project.pop('enabled_mcp_servers')
    projects.save_project(PROJECT['id'], project)
    assert http.put(base + '/claude-account-connectors', json=settings).status_code == 409
    response = http.get(base + '/connectors').get_json()
    drive = next(row for row in response['connectors'] if row['name'] == DRIVE.name)
    assert drive['enabled'] and drive['unattended_enabled'] and not drive['configurable']


@pytest.mark.parametrize('failure', [RuntimeError('timed out'), KeyError('mcpServers'), AttributeError('get')])
def test_failed_refresh_keeps_last_inventory_and_can_retry(failure, monkeypatch):
    def fail(binary):
        raise failure

    monkeypatch.setattr(account, '_probe', fail)
    monkeypatch.setattr(account, '_records', (DRIVE,))
    monkeypatch.setattr(account, '_state', 'ready')
    monkeypatch.setattr(account, '_expires', 0.0)
    monkeypatch.setattr(account, '_refreshing', True)
    account._refresh('claude')
    assert (account._records, account._state, account._refreshing) == ((DRIVE,), 'unavailable', False)
