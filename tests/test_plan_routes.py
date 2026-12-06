"""MC-1174: GET/PUT /api/project/<pid>/agent/<sid>/plan -- who may touch a plan.

Rules pinned here:
1. A session writes only its OWN plan. "Own" is the server's call: the OS-level
   attribution `mc.dispatch_lineage.attributed_caller_session` (the same lookup
   `/agent/dispatch` and agent-proposed backlog items use), never a body field
   and never an Origin header an agent can forge.
2. The dashboard (a browser Origin and no attribution to a managed agent) may
   READ any plan, and may not write one.
3. An unattributed caller with no Origin (a bare curl the OS cannot tie to a
   session) is refused both ways: it cannot show the plan is its own.
4. Bad bodies are refused with 400 and nothing is written.
"""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ORIGIN = {'Origin': 'http://localhost:5199'}
UNITS = [{'id': 'u1', 'title': 'first', 'state': 'pending'},
         {'id': 'u2', 'title': 'second', 'state': 'done'}]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprints on first import)
    from mc import dispatch_lineage, plan_record, state

    monkeypatch.setattr(plan_record, 'plan_dir', lambda: tmp_path / 'plan_records')
    server.app.config['TESTING'] = True
    c = server.app.test_client()
    c.attributed = ''

    monkeypatch.setattr(dispatch_lineage, 'attributed_caller_session',
                        lambda *a, **k: c.attributed)
    for sid in ('S1', 'S2'):
        monkeypatch.setitem(state.agent_sessions, sid, {
            'session_id': sid, 'status': 'idle', 'project_id': 'tproj'})
    return c


def _url(sid='S1', pid='tproj'):
    return f'/api/project/{pid}/agent/{sid}/plan'


def test_session_writes_and_reads_its_own_plan(client):
    client.attributed = 'S1'
    r = client.put(_url('S1'), json={'units': UNITS})
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['plan']['session_id'] == 'S1' and body['plan']['project_id'] == 'tproj'
    g = client.get(_url('S1')).get_json()
    assert [u['id'] for u in g['plan']['units']] == ['u1', 'u2']
    assert g['stalled'] is False


def test_session_cannot_write_another_sessions_plan(client):
    client.attributed = 'S2'
    r = client.put(_url('S1'), json={'units': UNITS})
    assert r.status_code == 403
    client.attributed = 'S1'
    assert client.get(_url('S1')).get_json()['plan'] is None, 'nothing was written'


def test_session_cannot_read_another_sessions_plan(client):
    client.attributed = 'S1'
    client.put(_url('S1'), json={'units': UNITS})
    client.attributed = 'S2'
    assert client.get(_url('S1')).status_code == 403


def test_a_body_field_cannot_claim_the_session(client):
    client.attributed = 'S2'
    r = client.put(_url('S1'), json={'units': UNITS, 'session_id': 'S1'})
    assert r.status_code == 403


def test_unattributed_caller_with_no_origin_is_refused(client):
    client.attributed = ''
    assert client.put(_url('S1'), json={'units': UNITS}).status_code == 403
    assert client.get(_url('S1')).status_code == 403


def test_forged_origin_does_not_make_an_agent_a_person(client):
    client.attributed = 'S2'
    assert client.put(_url('S1'), json={'units': UNITS}, headers=ORIGIN).status_code == 403
    client.attributed = 'S1'
    client.put(_url('S1'), json={'units': UNITS})
    client.attributed = 'S2'
    assert client.get(_url('S1'), headers=ORIGIN).status_code == 403


def test_dashboard_may_read_any_plan_but_not_write(client):
    client.attributed = 'S1'
    client.put(_url('S1'), json={'units': UNITS})
    client.attributed = ''
    g = client.get(_url('S1'), headers=ORIGIN)
    assert g.status_code == 200 and g.get_json()['plan']['units'][0]['id'] == 'u1'
    assert client.put(_url('S1'), json={'units': []}, headers=ORIGIN).status_code == 403


def test_dashboard_read_of_a_session_with_no_plan(client):
    client.attributed = ''
    g = client.get(_url('S2'), headers=ORIGIN)
    assert g.status_code == 200 and g.get_json() == {'plan': None, 'stalled': False}


def test_project_in_the_path_must_match_the_session(client):
    client.attributed = 'S1'
    assert client.put(_url('S1', pid='other'), json={'units': UNITS}).status_code == 404


@pytest.mark.parametrize('body', [
    {}, {'units': 'x'}, {'units': [{'id': 'a', 'title': 't', 'state': 'nope'}]},
    {'units': [{'id': 'a', 'title': 't', 'state': 'pending'},
               {'id': 'a', 'title': 't', 'state': 'done'}]},
])
def test_bad_body_is_400_and_writes_nothing(client, body):
    client.attributed = 'S1'
    assert client.put(_url('S1'), json=body).status_code == 400
    assert client.get(_url('S1')).get_json()['plan'] is None


def test_non_json_body_is_400(client):
    client.attributed = 'S1'
    r = client.put(_url('S1'), data='not json', headers={'Content-Type': 'application/json'})
    assert r.status_code == 400


def test_unsafe_session_id_in_path_is_not_a_file_path(client):
    client.attributed = ''
    r = client.get('/api/project/tproj/agent/..%5Cx/plan', headers=ORIGIN)
    assert r.status_code in (400, 404)


def test_stalled_flag_is_readable(client, tmp_path):
    from mc import plan_record
    client.attributed = 'S1'
    client.put(_url('S1'), json={'units': UNITS})
    plan = plan_record.read('S1')
    plan['guard'] = {'hash': plan_record.units_hash(plan['units']), 'unchanged': 2,
                     'checks_sent': 2, 'stalled': True}
    import json
    (tmp_path / 'plan_records' / 'S1.json').write_text(json.dumps(plan), encoding='utf-8')
    client.attributed = ''
    assert client.get(_url('S1'), headers=ORIGIN).get_json()['stalled'] is True
