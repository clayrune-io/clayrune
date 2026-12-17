"""New Chat reuses the project's chosen lead across concurrent requests and restart."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from flask import Flask, jsonify, request

from mc import off_record
from mc.blueprints import agent_routes as routes
from mc.project_ledger_user_turn import track_human_send


def test_dispatch_reopens_only_the_lead_and_recovers_it_from_the_log(tmp_path, monkeypatch):
    import server

    project = {'id': 'lead-test', 'project_path': str(tmp_path), 'default_character': 'global:guide'}
    guide = {'scope': 'global', 'name': 'guide'}
    other = {'scope': 'global', 'name': 'other'}
    live = {}
    history = []
    launches = []
    sent = []

    def spawn(pid, task, resume_id, **kwargs):
        sid = kwargs.get('reuse_session_id') or f'extra-{len(launches)}'
        row = {'session_id': sid, 'project_id': pid, 'status': 'running',
               'trigger_type': 'manual', 'provider_session_id': f'native-{sid}',
               'character': other if kwargs.get('character') else guide,
               'incognito': kwargs['incognito']}
        launches.append(row)
        history.append(row)
        live[sid] = row
        return sid

    def send(pid):
        body = request.get_json()
        sent.append((pid, body['session_id'], body['message']))
        return jsonify(ok=True, session_id=body['session_id'])

    def dispatch(task, *, source='ui', **kwargs):
        with server.app.test_client() as client:
            response = client.post('/api/project/lead-test/agent/dispatch',
                                   json=dict(task=task, source=source, **kwargs))
            assert response.status_code == 200, response.get_json()
            return response.get_json()

    monkeypatch.setattr(routes, 'load_project', lambda _: project)
    monkeypatch.setattr(routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(routes, '_load_agent_log', lambda *a, **kw: history)
    monkeypatch.setattr(routes, 'agent_sessions', live)
    monkeypatch.setattr(routes, '_resolve_character', lambda _, ref, project=None: (other if ref else guide, ''))
    monkeypatch.setattr(routes, '_dispatch_agent_internal', spawn)
    monkeypatch.setattr(routes, 'agent_send', send)
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(dispatch, ('Start', 'Continue'))
    sid = first['session_id']
    assert second['session_id'] == sid
    assert len(launches) == 1 and len(sent) == 1
    assert list((tmp_path / 'project_ledgers').glob('*.lead.json'))

    assert dispatch('Private', incognito=True)['session_id'] != sid
    assert dispatch('Side work', character='global:other')['session_id'] != sid
    live.clear()
    reopened = dispatch('After restart')
    assert reopened['session_id'] == sid and reopened['reopened_lead']
    assert len(launches) == 3 and sent[-1] == ('lead-test', sid, 'After restart')

    automated = dispatch('Smoke fixture', source='agent')
    assert automated['session_id'] != sid and not automated.get('reopened_lead')
    assert len(launches) == 4 and len(sent) == 2


@pytest.mark.parametrize('existing_lead', [False, True], ids=['fresh', 'reopen'])
def test_lead_new_chat_only_prepares_pace_on_fresh_start(tmp_path, monkeypatch, existing_lead):
    import server

    lead_ref = 'global:guide'
    alternate = 'global:alternate'
    lead = {'scope': 'global', 'name': 'guide'}
    project = {'id': 'lead-test', 'project_path': str(tmp_path), 'default_character': lead_ref}
    history = [{'session_id': 'existing', 'character': lead, 'provider_session_id': 'native'}]
    pace_record = {'rerouted_from': lead_ref, 'reroute_reason': 'weekly limit'}
    prepare = Mock(return_value=(alternate, pace_record))
    launches = []

    def spawn(pid, task, resume_id, **kwargs):
        launches.append((pid, task, resume_id, kwargs))
        return kwargs['reuse_session_id']

    def send(pid):
        body = request.get_json()
        assert (pid, body['session_id'], body['message']) == ('lead-test', 'existing', 'Hello')
        return jsonify(ok=True, session_id=body['session_id'])

    monkeypatch.setattr(routes, 'load_project', lambda _: project)
    monkeypatch.setattr(routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(routes, '_load_agent_log', lambda *a, **kw: history if existing_lead else [])
    monkeypatch.setattr(routes, 'agent_sessions', {})
    monkeypatch.setattr(routes, '_resolve_character', lambda *a, **kw: (lead, ''))
    monkeypatch.setattr(routes, '_dispatch_agent_internal', spawn)
    monkeypatch.setattr(routes, 'agent_send', send)
    monkeypatch.setattr(routes._engine_pace_dispatch, 'prepare', prepare)
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})

    with server.app.test_client() as client:
        response = client.post('/api/project/lead-test/agent/dispatch',
                               json={'task': 'Hello', 'source': 'ui', 'character': lead_ref})

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    if existing_lead:
        prepare.assert_not_called()
        assert not launches
        assert body == {'ok': True, 'session_id': 'existing', 'reopened_lead': True}
        return

    prepare.assert_called_once_with(
        'lead-test', lead_ref, resume_id='', provider_override='', model_override='',
        effort_override=None, config=routes.state.CONFIG, load_project=routes.load_project,
        resolve_character=routes._resolve_character,
    )
    [(pid, task, resume_id, kwargs)] = launches
    assert (pid, task, resume_id) == ('lead-test', 'Hello', '')
    assert kwargs['character'] == alternate
    assert kwargs['display_task'] == '[Pace routing: global:guide -> global:alternate; weekly limit] Hello'
    sid = kwargs['reuse_session_id']
    assert sid
    assert body == {'ok': True, 'session_id': sid, **pace_record}


def test_only_acknowledged_on_record_human_messages_count_as_mail_answers(monkeypatch):
    app = Flask(__name__)
    calls = []
    monkeypatch.setattr(routes, 'agent_sessions', {'s1': {}})
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})
    monkeypatch.setattr('mc.project_ledger_user_turn.project_ledger.observe_user_turn',
                        lambda pid, sid, at: calls.append((pid, sid)))
    monkeypatch.setattr('mc.project_ledger_user_turn.caller_attribution.resolve_send',
                        lambda req, *_: ('dispatch', 'agent') if req.headers.get('X-Automated') else ('manual', ''))

    @app.post('/<project_id>/send')
    @track_human_send
    def send(project_id):
        return jsonify(ok=request.get_json().get('accepted', True), session_id='s1')

    origin = {'Origin': 'http://localhost'}
    with app.test_client() as client:
        client.post('/p/send', json={'accepted': False}, headers=origin)
        client.post('/p/send', json={'incognito': True}, headers=origin)
        client.post('/p/send', json={}, headers={**origin, 'X-Automated': 'yes'})
        client.post('/p/send', json={})
        client.post('/p/send', json={}, headers=origin)
    assert calls == [('p', 's1')]
