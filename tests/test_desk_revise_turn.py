"""A writer instruction from a Desk reply is recorded as sent by the server, at
dispatch, against its reply (unit 17, fix round 2; `mc/desk_revise_turn.py`).

Pinned: the first send launches once and marks the reply sent with the session; a
repeat for the same reply answers the first result and launches nothing, also after
the page's own report was lost; the page can no longer report a send itself; a send
that names another version or another instruction is refused; a dispatch that fails
gives the reply back.

Fix round 4: a missing session row is ambiguous, never proof of no launch (only a
`reserved` record relaunches on its own; a `launching` one waits for a person's Send
again); the dispatcher's real result settles the record (`failed` when no process
started); a repeat changes nothing on the piece whatever setup error follows."""
from __future__ import annotations

import json

import pytest

from mc import desk, desk_pieces as _pieces, desk_revise_launch
from mc.blueprints import desk_routes
from tests.test_desk_agent_chat import DASHBOARD_POST, URL, _thread, rig  # noqa: F401
from tests.test_desk_agent_place_review import _say as _review, post  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401

NOTE = 'Cut the second sentence.'


@pytest.fixture
def sendable(post, monkeypatch):  # noqa: F811
    (client, _, answer, _), piece, version = post
    launched = []
    started = {}   # launch id -> session, what the agent log would show

    def launch(pid, task, resume='', **kw):
        launched.append(task)
        assert 'trigger_type' not in kw   # the default stays: attendance and allowance key off it
        started[kw['trigger_id'].removeprefix(desk_revise_launch.STAMP_PREFIX)] = f'sess-{len(launched)}'
        return f'sess-{len(launched)}'

    monkeypatch.setattr(desk_routes, 'dispatch_agent', launch)
    monkeypatch.setattr(desk_revise_launch, 'lookup', lambda pid, launch_id: started.get(launch_id))
    _pieces.update_version(piece['id'], version, {'state': 'needs_review'})
    answer['text'] = json.dumps({'reply': 'Here is the instruction.', 'revise': NOTE})
    turn = _review(client, piece, version, 'shorter').get_json()['turns'][1]
    url = f"/api/desk/pieces/{piece['id']}/versions/{version}/revise"
    ask = lambda **over: client.post(  # noqa: E731
        url, json={'note': NOTE, 'desk_turn': {'agent_ref': 'global:dave', 'turn_id': turn['id']}, **over})
    ask.again = lambda: ask(desk_turn={'agent_ref': 'global:dave', 'turn_id': turn['id'], 'again': True})
    ask.started = started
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


def test_a_failed_dispatch_settles_the_reply_as_failed_and_a_press_sends_again(sendable, monkeypatch):
    client, launched, turn, ask, _, _ = sendable
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('down')))
    assert ask().status_code == 502
    assert _saved(client)['status'] == 'failed'
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: launched.append(1) or 'sess-2')
    assert ask().status_code == 202 and len(launched) == 1


def test_a_reply_being_sent_is_not_launched_twice(sendable):
    from mc import desk_revise_turn
    client, launched, turn, ask, piece, version = sendable
    ref = desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])
    desk_revise_launch.begin(ref, version, NOTE)     # a request in this process is launching it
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
    desk_revise_launch.begin(ref, version, NOTE)           # a send is already live
    assert ask().status_code == 409 and launched == []
    assert stored()['state'] == 'approved' and stored()['approved'] and stored()['slot_id'] == 'slot-1'


# -- Fenn 3, finding 1: a durable launch record, reconciled and never retried on a timer --

def _fail_writes_when(monkeypatch, status):
    """Make the Desk store refuse a write that carries a revise outcome in `status`."""
    real = desk._write_store
    state = {'on': True, 'hits': 0}

    def write(store, *a, **k):
        if state['on'] and f'"status": "{status}"' in json.dumps(store, default=str) \
                and '"kind": "revise"' in json.dumps(store, default=str):
            state['hits'] += 1
            raise OSError('disk full')
        return real(store, *a, **k)

    monkeypatch.setattr(desk, '_write_store', write)
    return state


def test_a_lost_receipt_then_a_retry_after_121_seconds_is_still_one_launch(sendable, monkeypatch):
    import time as _time
    client, launched, turn, ask, _, _ = sendable
    state = _fail_writes_when(monkeypatch, 'sent')
    first = ask()
    assert first.status_code == 202 and first.get_json()['session_id'] == 'sess-1'
    assert state['hits'] >= 1 and len(launched) == 1
    assert _saved(client)['status'] == 'launching' and _saved(client)['launch_id']   # the receipt never landed
    state['on'] = False
    later = _time.time() + 121
    monkeypatch.setattr(_time, 'time', lambda: later)
    again = ask()
    assert again.status_code == 202, again.get_json()
    assert again.get_json() == {'ok': True, 'session_id': 'sess-1', 'repeat': True}
    assert len(launched) == 1
    assert _saved(client) == {'kind': 'revise', 'status': 'sent', 'session_id': 'sess-1'}


def test_a_launch_record_that_cannot_be_written_launches_nothing(sendable, monkeypatch):
    client, launched, turn, ask, _, _ = sendable
    state = _fail_writes_when(monkeypatch, 'reserved')
    failed = ask()
    assert failed.status_code == 500 and 'nothing was sent' in failed.get_json()['error']
    assert state['hits'] == 1 and launched == []
    state['on'] = False
    assert _saved(client)['status'] == 'proposed'
    assert ask().status_code == 202 and len(launched) == 1


def test_a_restart_between_launch_and_settlement_is_still_one_launch(sendable, monkeypatch):
    client, launched, turn, ask, _, _ = sendable
    state = _fail_writes_when(monkeypatch, 'sent')
    assert ask().status_code == 202 and len(launched) == 1
    state['on'] = False
    desk_revise_launch._launching.clear()      # a new process: nothing in memory but the record on disk
    again = ask()
    assert again.status_code == 202 and again.get_json()['session_id'] == 'sess-1'
    assert len(launched) == 1


def test_a_reserved_record_with_no_session_launches_once(sendable, monkeypatch):
    """Crash after the reservation, before the launch call began: nothing can have
    started, so the next request takes the reply with a new launch id and launches once."""
    client, launched, turn, ask, piece, version = sendable
    from mc import desk_revise_turn
    ref = desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])
    dead = desk_revise_launch.begin(ref, version, NOTE).launch_id
    assert _saved(client)['status'] == 'reserved'
    desk_revise_launch._launching.clear()
    assert ask().status_code == 202 and len(launched) == 1
    assert dead not in ask.started and _saved(client)['status'] == 'sent'


def test_a_request_that_cannot_read_what_started_launches_nothing(sendable, monkeypatch):
    client, launched, turn, ask, piece, version = sendable
    from mc import desk_revise_turn
    ref = desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])
    launch_id = desk_revise_launch.begin(ref, version, NOTE).launch_id
    desk_revise_launch.mark_launching(ref, version, NOTE, launch_id)
    desk_revise_launch._launching.clear()

    def broken(project_id, launch_id):
        raise ValueError('conversation log has invalid rows')

    monkeypatch.setattr(desk_revise_launch, 'lookup', broken)
    refused = ask()
    assert refused.status_code == 409 and launched == []
    assert _saved(client)['status'] == 'launching'


def test_the_launch_id_is_found_on_a_live_session_and_in_the_agent_log(monkeypatch):
    from mc.blueprints import agent_routes
    row = {'trigger_type': 'manual', 'trigger_id': 'desk-revise-lid-1', 'session_id': 'logged'}
    monkeypatch.setattr(agent_routes, 'agent_sessions',
                        {'live': {'session_id': 'live', 'trigger_type': 'manual', 'trigger_id': 'desk-revise-lid-2'}})
    monkeypatch.setattr(agent_routes, '_load_agent_log',
                        lambda pid, strict=False: [{'trigger_type': 'manual', 'trigger_id': 'lid-1'}, row])
    assert desk_revise_launch.find_session('alpha', 'lid-2') == 'live'
    assert desk_revise_launch.find_session('alpha', 'lid-1') == 'logged'
    assert desk_revise_launch.find_session('alpha', 'lid-9') is None


# -- Fix round 4 ------------------------------------------------------------------------

def _ref(piece, turn):
    from mc import desk_revise_turn
    return desk_revise_turn.Ref(piece['projectId'], 'global:dave', turn['id'])


def test_a_lost_receipt_and_an_evicted_session_row_is_one_launch_until_a_person_sends_again(sendable, monkeypatch):
    """Fenn 4, blocker 1: the receipt write fails and the agent log has since dropped the
    session row. Missing evidence is ambiguous: a Retry launches nothing and says it cannot
    confirm; a person's Send again is a second, deliberate launch under a new id."""
    from mc.blueprints import agent_routes
    client, launched, turn, ask, _, _ = sendable
    state = _fail_writes_when(monkeypatch, 'sent')
    assert ask().status_code == 202 and len(launched) == 1
    first_id = _saved(client)['launch_id']
    state['on'] = False
    # The real lookup, over an agent log that no longer holds the row and an empty live registry.
    monkeypatch.setattr(agent_routes, 'agent_sessions', {})
    monkeypatch.setattr(agent_routes, '_load_agent_log', lambda pid, strict=False: [])
    monkeypatch.setattr(desk_revise_launch, 'lookup', desk_revise_launch.find_session)
    retry = ask()
    assert retry.status_code == 409 and retry.get_json()['code'] == 'unconfirmed'
    assert len(launched) == 1
    assert _saved(client)['status'] == 'launching' and _saved(client)['launch_id'] == first_id
    again = ask.again()
    assert again.status_code == 202 and len(launched) == 2
    saved = _saved(client)
    assert saved['status'] == 'sent' and saved['session_id'] == 'sess-2'
    assert saved['resent_from'] == first_id
    assert sorted(ask.started.values()) == ['sess-1', 'sess-2']


def test_send_again_still_answers_a_session_that_turns_up(sendable, monkeypatch):
    """A person pressing Send again after the row came back must not double-send."""
    client, launched, turn, ask, _, _ = sendable
    state = _fail_writes_when(monkeypatch, 'sent')
    assert ask().status_code == 202
    state['on'] = False
    answered = ask.again()
    assert answered.status_code == 202 and answered.get_json()['session_id'] == 'sess-1'
    assert len(launched) == 1 and _saved(client)['status'] == 'sent'


def test_a_plain_request_never_sends_again_by_itself(sendable):
    client, launched, turn, ask, piece, version = sendable
    ref = _ref(piece, turn)
    lid = desk_revise_launch.begin(ref, version, NOTE).launch_id
    desk_revise_launch.mark_launching(ref, version, NOTE, lid)
    desk_revise_launch._launching.clear()
    for _ in range(3):
        assert ask().status_code == 409
    assert launched == []
    assert ask.again().status_code == 202 and len(launched) == 1
    assert _saved(client)['resent_from'] == lid


def _registered_but_never_started(monkeypatch, *, raises):
    """The dispatcher registers the session, then fails before any process exists."""
    from mc.blueprints import agent_routes
    sessions, processes = {}, []
    monkeypatch.setattr(agent_routes, 'agent_sessions', sessions)
    monkeypatch.setattr(agent_routes, '_load_agent_log', lambda pid, strict=False: [])
    monkeypatch.setattr(desk_revise_launch, 'lookup', desk_revise_launch.find_session)
    monkeypatch.setattr(desk_revise_launch, 'start_state', desk_revise_launch.find_start_state)

    def dispatcher(pid, task, resume='', **kw):
        sessions['s-err'] = {'session_id': 's-err', 'trigger_id': kw['trigger_id'], 'status': 'error',
                             'proc': None, 'process_alive': False}
        if raises:
            raise FileNotFoundError('codex is not installed')
        return 's-err'

    monkeypatch.setattr(desk_routes, 'dispatch_agent', dispatcher)
    return sessions, processes


@pytest.mark.parametrize('raises', [True, False])
def test_a_dispatcher_that_starts_no_process_settles_failed_and_never_answers_success(sendable, monkeypatch, raises):
    """Fenn 4, blocker 2: the session is registered, in error, with zero writers started.
    The record is `failed`, the page is told so, and a repeat is not success."""
    client, launched, turn, ask, _, _ = sendable
    _, processes = _registered_but_never_started(monkeypatch, raises=raises)
    first = ask()
    assert first.status_code == 502 and 'session_id' not in first.get_json()
    assert _saved(client)['status'] == 'failed' and processes == [] and launched == []
    again = ask()
    assert again.status_code == 502 and 'repeat' not in again.get_json() and 'session_id' not in again.get_json()
    assert _saved(client)['status'] == 'failed'


def test_a_failed_send_is_sent_again_by_a_plain_press_once_the_dispatcher_works(sendable, monkeypatch):
    client, launched, turn, ask, _, _ = sendable
    _registered_but_never_started(monkeypatch, raises=True)
    assert ask().status_code == 502
    failed_id = _saved(client)['launch_id']
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: launched.append(1) or 'sess-ok')
    monkeypatch.setattr(desk_revise_launch, 'lookup', lambda pid, lid: None)
    good = ask()
    assert good.status_code == 202 and good.get_json()['session_id'] == 'sess-ok' and len(launched) == 1
    assert _saved(client)['resent_from'] == failed_id


def test_a_launch_that_raised_after_a_process_started_is_still_sent(sendable, monkeypatch):
    from mc.blueprints import agent_routes
    client, launched, turn, ask, _, _ = sendable
    sessions = {}
    monkeypatch.setattr(agent_routes, 'agent_sessions', sessions)
    monkeypatch.setattr(agent_routes, '_load_agent_log', lambda pid, strict=False: [])
    monkeypatch.setattr(desk_revise_launch, 'lookup', desk_revise_launch.find_session)
    monkeypatch.setattr(desk_revise_launch, 'start_state', desk_revise_launch.find_start_state)

    def dispatcher(pid, task, resume='', **kw):
        sessions['s-run'] = {'session_id': 's-run', 'trigger_id': kw['trigger_id'], 'status': 'running',
                             'proc': object(), 'process_alive': True}
        raise RuntimeError('after the process started')

    monkeypatch.setattr(desk_routes, 'dispatch_agent', dispatcher)
    sent = ask()
    assert sent.status_code == 202 and sent.get_json()['session_id'] == 's-run'
    assert _saved(client) == {'kind': 'revise', 'status': 'sent', 'session_id': 's-run'}


def _approved_sibling(piece):
    from mc import desk_accounts as _accounts
    _accounts.create_account('x', '@second', account_id='ch-in')
    _pieces.add_version(piece['id'], 'ch-in', body='A second voice.')
    sibling = next(v for v in _pieces.get_stored_piece(piece['id'])['versions'] if v['account_id'] == 'ch-in')['id']
    with desk._store_lock:
        store = desk._read_store()
        v = next(v for v in store['pieces'][piece['id']]['versions'] if v['id'] == sibling)
        v.update(state='approved', approved={'at': '2026-12-08T10:00:00+00:00'}, slot_id='slot-1')
        desk._write_store(store)
    return lambda: next(v for v in _pieces.get_stored_piece(piece['id'])['versions'] if v['id'] == sibling)


def _setup_error(monkeypatch, which):
    """One of the four setup errors, and the status the route answers it with."""
    if which == 'project':
        monkeypatch.setattr(desk_routes, 'load_project', lambda pid: None)
        return 404
    if which == 'agent_pick':
        monkeypatch.setattr(desk_routes, '_desk_agent_ref', lambda project, camp: None)
        return 409
    if which == 'engine':
        monkeypatch.setattr(desk_routes, '_engine_kwargs',
                            lambda *a: ({}, (desk_routes.jsonify({'error': 'engine'}), 409)))
        return 409
    monkeypatch.setattr(desk_routes, 'dispatch_agent', None)
    return 503


SETUP_ERRORS = ['project', 'agent_pick', 'engine', 'dispatch_unwired']


@pytest.mark.parametrize('which', SETUP_ERRORS)
@pytest.mark.parametrize('reply_state', ['reserved', 'launching'])
def test_a_repeat_with_a_setup_error_leaves_the_siblings_approval_and_slot(sendable, monkeypatch, which, reply_state):
    """Fenn 4, blocker 3: the saved decision is read before any of the four holds."""
    client, launched, turn, ask, piece, version = sendable
    stored = _approved_sibling(piece)
    ref = _ref(piece, turn)
    lid = desk_revise_launch.begin(ref, version, NOTE).launch_id
    if reply_state == 'launching':
        desk_revise_launch.mark_launching(ref, version, NOTE, lid)
        desk_revise_launch._launching.clear()
    before = (stored()['state'], stored()['approved'], stored()['slot_id'])
    assert before[0] == 'approved'
    status = _setup_error(monkeypatch, which)
    assert ask().status_code == status and launched == []
    assert (stored()['state'], stored()['approved'], stored()['slot_id']) == before


@pytest.mark.parametrize('which', SETUP_ERRORS)
def test_a_first_request_with_a_setup_error_still_holds_the_post(sendable, monkeypatch, which):
    client, launched, turn, ask, piece, version = sendable
    stored = _approved_sibling(piece)
    status = _setup_error(monkeypatch, which)
    assert ask().status_code == status and launched == []
    assert stored()['state'] == 'needs_review' and not stored().get('approved') and not stored().get('slot_id')
