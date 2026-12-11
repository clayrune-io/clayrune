"""U4: Undo is a person's click on a saved receipt, and refuses when the post moved on."""
from __future__ import annotations

import json

from mc import caller_attribution, desk
from mc import desk_pieces as pieces
from tests.test_desk_agent_chat import DASHBOARD_POST, URL, _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401


def _act(answer, acts):
    answer['text'] = json.dumps({'reply': 'Done.', 'suggest': None, 'act': acts})


def _titles():
    return sorted(p['title'] for p in desk._read_store().get('pieces', {}).values())


def _undo(client, turn, act='a1', *, body=None, headers=DASHBOARD_POST):
    ref = 'global:dave' if body is None else body
    payload = {'agent_ref': ref} if body is None else body
    return client.post(f'{URL}/{turn["id"]}/acts/{act}/undo', json=payload, headers=headers)


def _made(rig_, title='Undo me'):
    client, _, answer, _ = rig_
    _act(answer, [{'verb': 'create_piece', 'kind': 'post', 'title': title}])
    assert _send(client, 'make one').status_code == 200
    return _thread(client)[-1]


def test_person_undo_reverses_the_action_and_the_receipt_survives_reload(rig):
    client = rig[0]
    turn = _made(rig)
    assert _titles() == ['Undo me']
    response = _undo(client, turn)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['undone']['status'] == 'undone'
    assert _titles() == []
    assert _thread(client)[-1]['acts']['items'][0]['status'] == 'undone'


def test_undo_of_a_text_change_restores_the_text(rig):
    client, _, answer, _ = rig
    piece = pieces.create_piece(None, 'post', 'Draft', project_id='alpha', body='old words')
    answer['text'] = json.dumps({'reply': 'ok', 'suggest': None,
                                 'act': [{'verb': 'set_text', 'piece_id': piece['id'], 'value': 'new words'}]})
    assert _send(client, 'reword it').status_code == 200
    assert desk._read_store()['pieces'][piece['id']]['body'] == 'new words'
    turn = _thread(client)[-1]
    assert _undo(client, turn).status_code == 200
    assert desk._read_store()['pieces'][piece['id']]['body'] == 'old words'


def test_agent_caller_cannot_undo(rig, monkeypatch):
    client = rig[0]
    turn = _made(rig)
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *_: caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'agent-1'))
    assert _undo(client, turn).status_code == 403
    assert _titles() == ['Undo me']


def test_unattended_caller_cannot_undo(rig, monkeypatch):
    client = rig[0]
    turn = _made(rig)
    monkeypatch.setattr('mc.unattended.agent_sessions', {'sid': {'status': 'running', 'trigger_type': 'dispatch'}})
    assert _undo(client, turn, headers={}).status_code == 403
    assert _titles() == ['Undo me']


def test_undo_is_refused_once_the_post_was_changed_since(rig):
    client = rig[0]
    turn = _made(rig)
    pid = next(iter(desk._read_store()['pieces']))
    pieces.update_piece(pid, {'body': 'someone typed this'}, person=True)
    response = _undo(client, turn)
    assert response.status_code == 409
    assert _titles() == ['Undo me']
    assert _thread(client)[-1]['acts']['items'][0]['status'] == 'applied'


def test_second_undo_and_unknown_action_and_bad_body(rig):
    client = rig[0]
    turn = _made(rig)
    assert _undo(client, turn).status_code == 200
    assert _undo(client, turn).status_code == 409
    assert _undo(client, turn, act='a9').status_code == 404
    assert _undo(client, turn, body={}).status_code == 400
    assert _undo(client, turn, body={'agent_ref': 'global:dave', 'x': 1}).status_code == 400
    assert _undo(client, {'id': 'nope'}).status_code == 404
