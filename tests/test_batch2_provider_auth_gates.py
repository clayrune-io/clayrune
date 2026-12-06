"""MC-1195: attribution and dashboard proof for provider auth entry points."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_batch2_project_write_gates import app, check_callers  # noqa: F401


@pytest.mark.parametrize('url, passcode, effect', [
    ('/api/agent/claude/auth-probe', False, 'probe'),
    ('/api/claude/auth-probe', False, 'probe'),
    ('/api/agent/claude/auth-login-remote', False, 'remote'),
    ('/api/agent/claude/auth-login', True, 'launch'),
    ('/api/claude/login-launch', True, 'launch'),
    ('/api/agent/provider/claude/login-launch', True, 'launch'),
    ('/api/agent/claude/auth-logout', True, 'logout'),
])
def test_provider_auth_gate(app, monkeypatch, url, passcode, effect):
    from mc.blueprints import agent_routes

    probe = Mock(return_value={'ok': True})
    logout = Mock(return_value={'ok': True})
    launch = Mock(return_value=None)
    remote = Mock(return_value=({'ok': True}, 200))
    runtime = SimpleNamespace(resolve_binary=lambda: 'test-claude', auth_probe=probe, auth_logout=logout)
    monkeypatch.setattr(agent_routes._agent_runtime, 'get_runtime', lambda _: runtime)
    monkeypatch.setattr(agent_routes, '_launch_terminal_for_binary', launch)
    monkeypatch.setattr(agent_routes._signin_channel, 'terminal_only', lambda: True)
    monkeypatch.setattr(agent_routes, '_claude_terminal_signin', remote)

    assert check_callers(app, monkeypatch, 'POST', url, {}, passcode=passcode)['ok']
    {'probe': probe, 'remote': remote, 'launch': launch, 'logout': logout}[effect].assert_called_once()


def test_remote_login_code_gate(app, monkeypatch):
    from mc.blueprints import agent_routes

    stdin = BytesIO()
    session = {'proc': SimpleNamespace(stdin=stdin)}
    monkeypatch.setattr(agent_routes._signin_channel, 'terminal_only', lambda: False)
    monkeypatch.setattr(agent_routes, '_captured_login_sessions', {'claude': session})
    monkeypatch.setattr(agent_routes._time, 'sleep', Mock())
    assert check_callers(app, monkeypatch, 'POST', '/api/agent/claude/auth-login-remote/code',
                         {'code': 'fixture'})['ok']
    assert stdin.getvalue() == b'fixture\n'


def test_provider_environment_gate(app, monkeypatch):
    from mc.blueprints import agent_routes

    key = 'CLAYRUNE_GATE_TEST_TOKEN'
    monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(agent_routes, '_load_provider_env_file', dict)
    save = Mock()
    monkeypatch.setattr(agent_routes, '_save_provider_env_file', save)
    monkeypatch.setattr(agent_routes._provider_env_scope, 'note_saved', Mock())
    # Empty value also exercises the normal clear path without leaving state behind.
    assert check_callers(app, monkeypatch, 'POST', '/api/agent/provider/claude/env',
                         {'key': key, 'value': ''})['key'] == key
    save.assert_called_once_with({'claude': {key: ''}})
