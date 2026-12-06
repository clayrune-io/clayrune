"""MC-1195: dashboard passcode is required on rule writes and passkey finish."""
from unittest.mock import Mock

import pytest

from test_batch2_project_write_gates import app, check_callers  # noqa: F401


@pytest.mark.parametrize('shared', [False, True])
def test_rules_write_gate(app, monkeypatch, tmp_path, shared):
    from mc.blueprints import project_routes

    project = {'id': 'fixture', 'project_path': str(tmp_path)}
    monkeypatch.setattr(project_routes, 'load_project', lambda _: project)
    monkeypatch.setattr(project_routes, '_validate_project_path', lambda _: True)
    monkeypatch.setattr(project_routes, 'SHARED_RULES_PATH', tmp_path / 'SHARED_RULES.md')
    url = '/api/rules/shared' if shared else '/api/project/fixture/rules'
    field = 'shared_rules' if shared else 'agent_rules'
    assert check_callers(app, monkeypatch, 'PUT', url, {field: 'fixture'}, passcode=True)['ok']
    assert (tmp_path / f'{field.upper()}.md').read_text(encoding='utf-8') == 'fixture'


def test_passkey_finish_checks_attribution_and_passcode_before_consuming(app, monkeypatch):
    from mc.blueprints import passkey_routes

    monkeypatch.setattr(passkey_routes, '_PORT', 5199)
    monkeypatch.setattr(passkey_routes, '_library_refusal', lambda: None)
    consume = Mock(side_effect=passkey_routes.ExpiredCeremony())
    monkeypatch.setattr(passkey_routes.CEREMONIES, 'consume', consume)
    monkeypatch.setattr(passkey_routes.audit, 'record', Mock())
    result = check_callers(app, monkeypatch, 'POST', '/api/passkeys/register/finish',
                           {'ceremony_id': 'fixture', 'credential': {}},
                           passcode=True, human_status=410, unattended_error='host_only')
    assert result['error'] == passkey_routes.ExpiredCeremony.code
    consume.assert_called_once()
