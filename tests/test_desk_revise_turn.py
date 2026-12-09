"""A writer instruction from a Desk reply is recorded as sent by the server, at
dispatch, against its reply (unit 17, fix round 2; `mc/desk_revise_turn.py`).

Pinned: the first send launches once and marks the reply sent with the session; a
repeat for the same reply answers the first result and launches nothing, also after
the page's own report was lost; the page can no longer report a send itself; a send
that names another version or another instruction is refused; a dispatch that fails
gives the reply back."""
from __future__ import annotations

import json

import pytest

from mc import desk_pieces as _pieces
from mc.blueprints import desk_routes
from tests.test_desk_agent_chat import DASHBOARD_POST, URL, _thread, rig  # noqa: F401
from tests.test_desk_agent_place_review import _say as _review, post  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401

NOTE = 'Cut the second sentence.'


@pytest.fixture
def sendable(post, monkeypatch):  # noqa: F811
    (client, _, answer, _), piece, version = post
    launched = []

    def launch(pid, task, resume='', **kw):
        launched.append(task)
        return f'sess-{len(launched)}'

    monkeypatch.setattr(desk_routes, 'dispatch_agent', launch)
    _pieces.update_version(piece['id'], version, {'state': 'needs_review'})
    answer['text'] = json.dumps({'reply': 'Here is the instruction.', 'revise': NOTE})
    turn = _review(client, piece, version, 'shorter').get_json()['turns'][1]
    url = f"/api/desk/pieces/{piece['id']}/versions/{version}/revise"
    ask = lambda **over: client.post(  # noqa: E731
        url, json={'note': NOTE, 'desk_turn': {'agent_ref': 'global:dave', 'turn_id': turn['id']}, **over})
    return client, launched, turn, ask, piece, version


def _saved(client):
    return _thread(client)[-1]['outcome']


def test_the_first_send_marks_the_reply_sent_and_a_repeat_launches_nothing(sendable):
    client, launched, turn, ask, _, _ = sendable
    first = ask()
    assert first.status_code == 202, first.get_json()
    assert first.get_json()['session_id'] == 'sess-1' and len(launched) == 1
    assert _saved(client) == {'kind': 'revise', 'status': 'sent', 'session_id': 'sess-1'}
    again = ask()
    assert again.status_code == 202
    assert again.get_json() == {'ok': True, 'session_id': 'sess-1', 'repeat': True}
    assert len(launched) == 1


def test_a_send_is_remembered_whatever_the_page_reported(sendable):
    client, launched, turn, ask, _, _ = sendable
    ask()
    failed = client.post(f'{URL}/outcome', headers=DASHBOARD_POST,
                         json={'agent_ref': 'global:dave', 'turn_id': turn['id'], 'status': 'failed'})
    assert failed.get_json()['outcome']['status'] == 'sent'
    assert _saved(client)['status'] == 'sent'


def test_the_page_cannot_report_a_send_itself(sendable):
    client, _, turn, _, _, _ = sendable
    refused = client.post(f'{URL}/outcome', headers=DASHBOARD_POST,
                          json={'agent_ref': 'global:dave', 'turn_id': turn['id'], 'status': 'sent'})
    assert refused.status_code == 400
    assert _saved(client)['status'] == 'proposed'


def test_a_send_that_does_not_match_its_reply_is_refused(sendable):
    client, launched, turn, ask, piece, _ = sendable
    assert ask(note='Something else.').status_code == 409
    assert ask(desk_turn={'agent_ref': 'global:dave', 'turn_id': 'tn-nope'}).status_code == 404
    assert ask(desk_turn={'agent_ref': 'global:dave'}).status_code == 400
    assert launched == [] and _saved(client)['status'] == 'proposed'


def test_a_failed_dispatch_gives_the_reply_back(sendable, monkeypatch):
    client, launched, turn, ask, _, _ = sendable
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down')))
    assert ask().status_code == 502
    assert _saved(client)['status'] == 'proposed'
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: launched.append(1) or 'sess-2')
    assert ask().status_code == 202 and len(launched) == 1


def test_a_reply_being_sent_is_not_launched_twice(sendable):
    from mc import desk_revise_turn
    client, launched, turn, ask, piece, version = sendable
    ref = desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])
    desk_revise_turn.reserve(ref, version, NOTE)
    assert ask().status_code == 409
    assert launched == []


def test_an_instruction_cut_at_a_space_is_still_sent(sendable, post):  # noqa: F811
    """Fenn 3, finding 6: the saved note and the received note are one canonical form,
    so the page's own verbatim note is never refused."""
    client, launched, _, _, piece, version = sendable
    answer = post[0][2]
    long_note = ('x' * 999) + ' ' + 'y' * 40            # character 1000 is a space
    answer['text'] = json.dumps({'reply': 'Here.', 'revise': long_note})
    turn = _review(client, piece, version, 'shorter').get_json()['turns'][1]
    saved = turn['revise']['note']
    sent = client.post(f"/api/desk/pieces/{piece['id']}/versions/{version}/revise",
                       json={'note': saved, 'desk_turn': {'agent_ref': 'global:dave', 'turn_id': turn['id']}})
    assert sent.status_code == 202, sent.get_json()
    assert len(launched) == 1


def test_a_reply_send_with_extra_directives_is_refused_not_answered_as_a_repeat(sendable):
    """Fenn 3, finding 7: style/selection/claim_id change the writer's brief, so a
    reply-bound call carrying them is refused, before and after the first send."""
    client, launched, _, ask, piece, _ = sendable
    for extra in ({'style': 'shorter'}, {'selection': 'the second sentence'}, {'claim_id': 'c1'}):
        assert ask(**extra).status_code == 400
    assert launched == [] and _saved(client)['status'] == 'proposed'
    assert ask().status_code == 202 and len(launched) == 1
    again = ask(style='shorter', selection='another passage')
    assert again.status_code == 400 and 'repeat' not in again.get_json()
    assert len(launched) == 1


def test_a_refused_repeat_leaves_the_other_versions_alone(sendable):
    """Fenn 3, finding 2: the live reservation is checked before the piece is touched,
    so a repeat that starts no work cannot withdraw a sibling version's approval."""
    from mc import desk_accounts as _accounts, desk_revise_turn
    from mc import desk
    client, launched, turn, ask, piece, version = sendable
    _accounts.create_account('x', '@second', account_id='ch-in')
    _pieces.add_version(piece['id'], 'ch-in', body='A second voice.')
    sibling = next(v for v in _pieces.get_stored_piece(piece['id'])['versions'] if v['account_id'] == 'ch-in')['id']
    with desk._store_lock:   # an approved version on another account, as the approval left it
        store = desk._read_store()
        v = next(v for v in store['pieces'][piece['id']]['versions'] if v['id'] == sibling)
        v.update(state='approved', approved={'at': '2026-12-08T10:00:00+00:00'}, slot_id='slot-1')
        desk._write_store(store)
    stored = lambda: next(v for v in _pieces.get_stored_piece(piece['id'])['versions'] if v['id'] == sibling)  # noqa: E731
    assert stored()['state'] == 'approved' and stored()['approved'] and stored()['slot_id'] == 'slot-1'
    ref = desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])
    desk_revise_turn.reserve(ref, version, NOTE)           # a send is already live
    assert ask().status_code == 409 and launched == []
    assert stored()['state'] == 'approved' and stored()['approved'] and stored()['slot_id'] == 'slot-1'
