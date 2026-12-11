"""U3: the Desk conversation turn carries actions, and only when a person typed it."""
from __future__ import annotations

import json

import pytest

from mc import caller_attribution, desk, state
from mc.desk_agent_act import journal
from tests.test_desk_agent_chat import (  # noqa: F401
    HOME, URL, _send, _thread, rig,
)
from tests.test_desk_campaign_chat import env  # noqa: F401


def _answer(answer, acts, reply='On it.'):
    answer['text'] = json.dumps({'reply': reply, 'suggest': None, 'act': acts})


def _titles():
    return sorted(p['title'] for p in desk._read_store().get('pieces', {}).values())


def _make(title='Launch note'):
    return {'verb': 'create_piece', 'kind': 'post', 'title': title}


def test_typed_message_runs_the_actions_and_keeps_a_receipt(rig):
    client, calls, answer, _ = rig
    _answer(answer, [_make()])
    response = _send(client, 'Start a post called Launch note')
    assert response.status_code == 200, response.get_json()
    assert _titles() == ['Launch note']
    turn = _thread(client)[-1]
    item = turn['acts']['items'][0]
    assert (item['verb'], item['status']) == ('create_piece', 'applied')
    assert turn['text'] == 'On it.'
    assert 'act' not in turn


def test_the_instruction_tells_the_agent_what_it_may_and_may_not_do(rig):
    client, calls, answer, _ = rig
    _send(client, 'hi')
    system = json.dumps(calls[-1], default=str)
    assert 'create_piece' in system and 'ACTIONS' in system
    assert 'approve, submit for review, publish' in system


def test_an_action_only_reply_gets_a_sentence_from_the_receipt(rig):
    client, _, answer, _ = rig
    _answer(answer, [_make('Quiet one')], reply='')
    response = _send(client, 'do it')
    assert response.status_code == 200
    assert 'Quiet one' in _thread(client)[-1]['text']


def test_agent_attributed_post_cannot_trigger_an_action(rig, monkeypatch):
    client, calls, answer, _ = rig
    _answer(answer, [_make('Sneaky')])
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *_: caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'agent-1'))
    assert _send(client, 'make a post').status_code == 403
    assert not calls and _titles() == []


def test_unattended_post_cannot_trigger_an_action(rig, monkeypatch):
    client, calls, answer, _ = rig
    _answer(answer, [_make('Scheduled')])
    monkeypatch.setattr('mc.unattended.agent_sessions', {'sid': {'status': 'running', 'trigger_type': 'dispatch'}})
    assert client.post(URL, json={'message': 'make a post', 'place': HOME}).status_code == 403
    assert not calls and _titles() == []


def test_kill_switch_drops_actions_and_says_so(rig, monkeypatch):
    client, _, answer, _ = rig
    monkeypatch.setattr(state, 'CONFIG', {'desk_agent_actions_enabled': False})
    _answer(answer, [_make('Blocked')])
    response = _send(client, 'make a post')
    assert response.status_code == 200
    assert _titles() == []
    turn = _thread(client)[-1]
    assert 'acts' not in turn and 'actions are off in Settings' in turn.get('refused', '')


def test_cap_runs_eight_and_reports_the_rest(rig):
    client, _, answer, _ = rig
    _answer(answer, [_make(f'P{i}') for i in range(11)])
    assert _send(client, 'ten posts').status_code == 200
    rec = _thread(client)[-1]['acts']
    assert len(rec['items']) == journal.MAX_ACTS == 8
    assert rec['not_run'] == 3 and len(_titles()) == 8


def test_unknown_verb_is_named_and_nothing_else_is_lost(rig):
    client, _, answer, _ = rig
    _answer(answer, [{'verb': 'publish', 'piece_id': 'x'}, {'verb': 'submit_for_review'}, _make('Fine')])
    assert _send(client, 'publish it').status_code == 200
    rec = _thread(client)[-1]['acts']
    assert rec['unknown'] == ['publish', 'submit_for_review']
    assert _titles() == ['Fine']


def test_later_turn_is_told_what_happened(rig):
    client, calls, answer, _ = rig
    _answer(answer, [_make('Remembered')])
    _send(client, 'one')
    _answer(answer, [])
    _send(client, 'two')
    sent = json.loads(calls[-1]['stdin_text'])['conversation']
    assert any('done:' in t['text'] and 'Remembered' in t['text'] for t in sent)


def test_a_failed_action_does_not_lose_the_reply_or_later_actions(rig):
    client, _, answer, _ = rig
    _answer(answer, [{'verb': 'set_text', 'piece_id': 'nope', 'body': 'x'}, _make('After')])
    assert _send(client, 'edit then add').status_code == 200
    turn = _thread(client)[-1]
    assert [i['status'] for i in turn['acts']['items']] == ['failed', 'applied']
    assert turn['text'] == 'On it.' and _titles() == ['After']
