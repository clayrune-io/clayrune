"""`POST .../chat/read`: the Desk conversation for a caller whose GETs lose the browser headers."""
from __future__ import annotations

from mc import caller_attribution, desk, unattended
from tests.test_desk_agent_chat import (  # noqa: F401
    DASHBOARD_POST, URL, _read, _send, env, rig,
)

READ = URL + '/read'


def _refused(response):
    assert response.status_code == 403, response.get_json()
    assert response.get_json()['error'] == 'human_only'
    assert 'thread' not in response.get_json()


def test_caller_with_no_origin_is_refused_before_any_lookup(rig):
    client, _, _, _ = rig
    _refused(client.post(READ, json={}))
    # A project that does not exist answers the same 403, not a 404.
    _refused(client.post('/api/desk/projects/nope/chat/read', json={}))


def test_managed_agent_is_refused_even_with_an_origin(rig, monkeypatch):
    client, _, _, _ = rig
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *_: caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'agent-1'))
    _refused(client.post(READ, json={}, headers=DASHBOARD_POST))


def test_unattended_caller_is_refused(rig):
    client, _, _, _ = rig
    unattended.agent_sessions['sched'] = {
        'status': 'running', 'trigger_type': 'schedule', 'project_id': 'alpha', 'session_id': 'sched'}
    _refused(client.post(READ, json={}))


def test_origin_only_caller_gets_what_the_get_gives_a_reader_and_nothing_is_written(rig):
    client, _, _, _ = rig
    assert _send(client).status_code == 200
    path = desk.STORE_PATH
    assert path is not None
    before = path.read_bytes()
    # What the phone app sends: Origin on the POST, no Sec-Fetch-* at all.
    posted = client.post(READ, json={}, headers=DASHBOARD_POST)
    assert posted.status_code == 200, posted.get_json()
    assert posted.cache_control.no_store
    got = _read(client)
    assert got.status_code == 200
    assert posted.get_json() == got.get_json()
    assert len(posted.get_json()['thread']) == 2
    assert path.read_bytes() == before


def test_get_still_refuses_a_request_without_browser_headers(rig):
    client, _, _, _ = rig
    _refused(client.get(URL))
