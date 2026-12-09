"""New Chat reuses the project's chosen lead across concurrent requests and restart."""
from concurrent.futures import ThreadPoolExecutor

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

    def dispatch(task, **kwargs):
        with server.app.test_client() as client:
            response = client.post('/api/project/lead-test/agent/dispatch',
                                   json=dict(task=task, source='ui', **kwargs))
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
