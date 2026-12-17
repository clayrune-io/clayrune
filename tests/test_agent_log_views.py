import gzip
import json

from flask import Flask
import pytest

from mc.blueprints import agent_routes as routes


LONG_TASK = 'Task title ' + 'task content ' * 800
LONG_SUMMARY = 'Full summary ' + 'summary content ' * 800


@pytest.fixture
def log_client(monkeypatch):
    rows = []
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(routes.bp)
    monkeypatch.setattr(routes, '_load_agent_log', lambda _: [dict(row) for row in rows])
    monkeypatch.setattr(routes, '_conversation_cutover', None)
    monkeypatch.setattr(routes, 'load_project', lambda _: {'project_path': 'fixture'})
    monkeypatch.setattr(routes, '_conversation_lineage', lambda *a, **kw: ({}, {}))
    monkeypatch.setattr(routes._human_only_gate, 'is_human_reader', lambda: True)
    return rows, app.test_client()


URL = '/api/project/p/agent/log'


def test_list_preserves_resume_and_rail_metadata_and_full_lookup(log_client, monkeypatch):
    rows, client = log_client
    row = {
        'session_id': 'session-1', 'claude_session_id': 'older',
        'provider_session_id': 'native', 'status': 'completed',
        'ts': '2026-12-16T12:00:00Z', 'num_turns': 4,
        'trigger_type': 'schedule', 'human_joined': True, 'source': 'agent',
        'spawned_by_session_id': 'parent', 'synthesized': True,
        'plan_file': '/plans/test.md', 'billing': 'api',
        'character': {'name': 'dave', 'scope': 'global', 'avatar': 'fig:test', 'engine': 'claude'},
        'task': LONG_TASK, 'summary': LONG_SUMMARY, 'usage': {'input_tokens': 7},
        'permission_denials': [{}], 'delegation_completion': {'text': LONG_SUMMARY},
    }
    rows.extend([row, {'session_id': 'head-mc', 'claude_session_id': 'head'}])
    monkeypatch.setattr(routes, '_conversation_lineage', lambda *a, **kw: (
        {'older': {'first_user': '', 'last_user': ''}}, {'older': 'head'},
    ))
    listed = client.get(URL + '?view=list').get_json()[0]
    for key in ('session_id', 'claude_session_id', 'provider_session_id', 'status',
                'ts', 'num_turns', 'trigger_type', 'human_joined', 'source',
                'spawned_by_session_id', 'synthesized', 'plan_file', 'billing'):
        assert listed[key] == row[key]
    assert listed['character'] == {'name': 'dave', 'scope': 'global', 'avatar': 'fig:test'}
    assert listed['rolled_into'] == 'head'
    assert listed['first_user'] == listed['last_user'] == ''
    assert listed['task'] == LONG_TASK[:90]
    assert {'summary', 'usage', 'permission_denials', 'delegation_completion'}.isdisjoint(listed)
    full_row = client.get(URL).get_json()[0]
    scoped = client.get(URL + '?session_id=session-1').get_json()
    assert client.get(URL + '?view=list&session_id=session-1').get_json() == scoped
    assert scoped[0]['task'] == LONG_TASK
    assert all(full_row[key] == value for key, value in row.items())


def test_completed_page_keeps_full_summaries_for_legacy_rows(log_client):
    rows, client = log_client
    rows.extend([
        {'session_id': 'h', 'hivemind_ws_id': 'workspace'},
        {'provider': 'codex', 'provider_session_id': 'native-old', 'task': LONG_TASK,
         'summary': LONG_SUMMARY, 'usage': {'input_tokens': 7, 'output_tokens': 2,
                                          'cache_read_input_tokens': 15, 'unread': 8}},
        {'session_id': 'same', 'summary': 'first'},
        {'session_id': 'same', 'summary': 'second'},
    ])
    page = client.get(URL + '?view=completed&limit=2').get_json()
    assert page['total'] == 3
    assert len(page['entries']) == 2
    legacy, first = page['entries']
    assert legacy['summary'] == LONG_SUMMARY
    assert legacy['task'] == LONG_TASK[:100]
    assert legacy['provider_session_id'] == 'native-old'
    assert legacy['usage'] == {'input_tokens': 7, 'output_tokens': 2,
                               'cache_read_input_tokens': 15}
    assert first['summary'] == 'first'
    assert client.get(URL + '?view=completed&limit=3').get_json()['entries'][-1]['summary'] == 'second'


@pytest.mark.parametrize('view', ['list', 'completed'])
def test_new_views_respect_off_record_redaction(log_client, monkeypatch, view):
    rows, client = log_client
    rows.append({'session_id': 'secret-chat', 'off_record': True,
                 'task': LONG_TASK, 'summary': LONG_SUMMARY})
    monkeypatch.setattr(routes._human_only_gate, 'is_human_reader', lambda: False)
    response = client.get(URL + '?view=' + view)
    assert response.status_code == 200
    assert b'secret-chat' in response.data
    assert b'Task title' not in response.data
    assert b'Full summary' not in response.data


def test_list_negotiates_gzip_without_changing_rows(log_client):
    rows, client = log_client
    rows.extend({'session_id': f'session-{i}', 'task': LONG_TASK} for i in range(50))
    plain = client.get(URL + '?view=list', headers={'Accept-Encoding': 'gzip;q=0'})
    zipped = client.get(URL + '?view=list', headers={'Accept-Encoding': 'gzip'})
    assert 'Content-Encoding' not in plain.headers
    assert zipped.headers['Content-Encoding'] == 'gzip'
    assert zipped.headers['Vary'] == 'Accept-Encoding'
    assert len(zipped.data) < len(plain.data)
    assert json.loads(gzip.decompress(zipped.data)) == plain.get_json()


def test_list_payload_budget_keeps_all_500_rows(log_client):
    rows, client = log_client
    for i in range(500):
        rows.append({
            'session_id': f'{i:012x}', 'claude_session_id': f'{i:036x}',
            'provider': 'claude', 'billing': 'subscription', 'status': 'completed',
            'ts': '2026-12-16T12:00:00Z', 'started_at': '2026-12-16T11:50:00Z',
            'character': {'scope': 'global', 'name': 'dave', 'avatar': 'fig:test', 'agent_name': 'Dave'},
            'source': 'agent', 'num_turns': 8, 'trigger_type': 'manual',
            'task': LONG_TASK, 'first_user': LONG_TASK[:300],
            'last_user': ('Latest message ' + 'latest content ' * 40)[:300],
            'summary': LONG_SUMMARY, 'delegation_completion': {'body': LONG_SUMMARY},
        })
    response = client.get(URL + '?view=list')
    assert len(response.get_json()) == 500
    assert len(response.data) < 300_000
