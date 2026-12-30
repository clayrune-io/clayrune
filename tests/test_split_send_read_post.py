"""`POST .../agent/split-send/<parent>/read`: "Send to new chat" on the phone, whose GETs lose the browser headers."""
from __future__ import annotations

from mc import human_only_gate, off_record
from tests import managed_caller
from tests.test_caller_attribution import PEER
from tests.test_conversation_forget import UI
from tests.test_split_send import harness, waiting  # noqa: F401

BROWSER_GET = {'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}


def _refused(response):
    assert response.status_code == 403, response.get_json()
    assert response.get_json()['error'] == 'human_only'
    assert 'items' not in response.get_json()


def test_phone_app_sees_the_waiting_message_its_get_is_refused(harness, monkeypatch):  # noqa: F811
    from mc.blueprints import split_send_routes
    monkeypatch.setattr(split_send_routes, 'refuse_non_human_reader', human_only_gate.refuse_non_human_reader)
    message = waiting(harness)
    client = harness.app.test_client()
    # The app's native GET carries no browser headers; its POST carries Origin.
    _refused(client.get(harness.url))
    posted = client.post(harness.url + '/read', json={}, headers=UI)
    assert posted.status_code == 200, posted.get_json()
    assert posted.get_json()['items'] == [{'id': message.message_id, 'phase': 'waiting'}]
    assert posted.get_json() == client.get(harness.url, headers=BROWSER_GET).get_json()
    assert not harness.launched


def test_caller_with_no_origin_is_refused(harness):  # noqa: F811
    waiting(harness)
    _refused(harness.app.test_client().post(harness.url + '/read', json={}))


def test_managed_agent_is_refused_even_with_an_origin(harness, monkeypatch):  # noqa: F811
    waiting(harness)
    managed_caller.install(monkeypatch, trigger_type='manual', from_session=True)
    _refused(harness.app.test_client().post(harness.url + '/read', json={'include_waiting_text': True},
                                          headers=UI, environ_overrides=PEER))


def test_main_can_render_earlier_waiting_messages_without_reading_private_chats(harness, monkeypatch):  # noqa: F811
    message = waiting(harness)
    client = harness.app.test_client()
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})
    req = {'json': {'include_waiting_text': True}, 'headers': UI}
    posted = client.post(harness.url + '/read', **req)
    assert posted.get_json()['items'] == [{'id': message.message_id, 'phase': 'waiting', 'text': str(message)}]
    parent = harness.url.rsplit('/', 1)[-1]
    monkeypatch.setattr(off_record, 'snapshot', lambda: {parent: 'forgotten'})
    assert client.post(harness.url + '/read', **req).get_json()['items'] == []
    assert not harness.launched
