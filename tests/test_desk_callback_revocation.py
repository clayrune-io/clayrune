"""Desk's callback follows its initial task through the real route and inbox boundaries."""

import json
import threading
from types import SimpleNamespace

import pytest

from mc import desk, desk_dispatch as dispatch, desk_dispatch_launch as launch
from mc import desk_dispatch_owner as owners
from mc.blueprints import agent_routes as ar
from mc.delegation_delivery import DeliveryStore, callback_payload, drain_once
from tests.test_desk_dispatch_studio import ARTICLE, STORYBOARD, rig, send_tool  # noqa: F401
from tests.test_one_process_per_conversation import _Proc


PID = 'alpha'
SID = 'child-1'
FIRST = f'{SID}:turn:1'
MESSAGE = 'Change the brief in the child chat'


@pytest.fixture
def child(rig, monkeypatch, tmp_path):
    rig.project['project_path'] = str(tmp_path)
    store = DeliveryStore(tmp_path / 'delivery.db')
    manager = SimpleNamespace(lock=threading.RLock(), session_ids=set())
    monkeypatch.setattr(ar, 'get_manager', lambda _: manager)
    monkeypatch.setattr(ar, 'load_project', rig.projects.get)
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(ar, '_delegation_app', rig.client.application)
    monkeypatch.setattr(ar, '_delivery_shutdown_requested', threading.Event())
    monkeypatch.setattr(ar, '_allowance_refusal', lambda *a, **kw: '')
    monkeypatch.setattr(ar, '_model_quota_blocked', lambda *a: '')
    monkeypatch.setattr(ar, '_log_agent_activity', lambda *a, **kw: None)
    monkeypatch.setattr(ar, '_clock_wrap', lambda p, s, text, *a: text)
    monkeypatch.setattr(ar, '_fresh_context_for', lambda *a: '')
    monkeypatch.setattr(ar, '_write_usage_breakdown_turn_start_checkpoint', lambda *_: None)

    def start(kind='article', *, omit_card=False):
        campaign = desk.create_campaign('Test', 'Test thesis', project_id=PID)['id']
        owner = {
            'campaign': owners.Owner('campaign', campaign),
            'article': ARTICLE,
            'storyboard': STORYBOARD,
            'agent': owners.Owner('agent', 'global:posy', PID,
                                  {'surface': 'campaign', 'campaign_id': campaign, 'piece_id': None}),
        }[kind]
        with monkeypatch.context() as m, dispatch.typed_turn(owner, rig.project, 'Posy', {
                'id': 'test-user', 'role': 'user', 'text': 'Send the original task'}) as turn:
            if omit_card:
                m.setattr(dispatch, '_append_dispatch', lambda *_: None)
            with dispatch.tool_session(turn) as token:
                assert send_tool(rig, token).status_code == 200
        assert store.allocate_turn(SID) == 1
        options = rig.launched[0]
        session = ar.agent_sessions[SID]
        session.update(session_id=SID, project_id=PID, status='idle', task=options['task'],
                       trigger_type=options['trigger_type'], trigger_id=options['trigger_id'],
                       _notify_session=owner.sink, _spawned_by=owner.sink, _delegation_turn=1,
                       _delivery_generation=1, provider='codex', mode='A',
                       provider_session_id='original-native', log_lines=[])
        ar._log_agent_dispatch_pending(session, strict=True, record_usage=False)
        return owner, session

    def bridge(row):
        response = rig.client.post(f'/api/project/{PID}/agent/delegation/inbox', json={
            'event_id': row['event_id'], 'parent_session_id': row['parent_session_id'],
            'payload': json.loads(row['payload'])['payload']})
        assert response.status_code == 202, response.get_json()

    def drain(db):
        return drain_once(db, send_outbox=bridge, process_inbox=ar._process_inbox)

    def thread(owner):
        key = 'thread' if owner.kind == 'storyboard' else 'chat'
        return owners.record(desk._read_store(strict=True), owner)[key]

    return SimpleNamespace(client=rig.client, start=start, store=store, drain=drain,
                           thread=thread, project=rig.project, path=tmp_path)


@pytest.mark.parametrize('route', ['steer', 'queue', 'followup', 'interrupt', 'revive',
                                    'job', 'job-evicted', 'question'])
def test_outside_input_retires_callback_across_restart(child, monkeypatch, route):
    owner, session = child.start()
    old_session = dict(session)
    original_log = [dict(ar._load_agent_log(PID)[0], status='interrupted')]
    delivered = []

    def write(_handle, prompt):
        assert child.store.completion_source_payload(launch.redirect_event(SID), PID, owner.sink)
        delivered.append(prompt)

    def pipe(_proc, prompt, **_kw):
        write(None, prompt() if callable(prompt) else prompt)
        return {'ack': 'written'}

    def runtime(provider):
        return SimpleNamespace(write_followup=write, capabilities=lambda: SimpleNamespace(
            mode_b_kind='native' if provider == 'claude' else 'none'))

    monkeypatch.setattr(ar._agent_runtime, 'get_runtime', runtime)
    monkeypatch.setattr(ar, '_bounded_stdin_write', pipe)
    monkeypatch.setattr(ar, '_followup_cwd_for', lambda *a: str(child.path))
    monkeypatch.setattr(ar._native_followup_context, 'refresh_stash', lambda *_a, **_kw: None)
    monkeypatch.setattr(ar._native_followup_context, 'message_for_turn', lambda _p, _s, msg: msg)
    monkeypatch.setattr(ar, '_mode_a_token_rollover', lambda *a: a[-1])
    monkeypatch.setattr(ar, '_bridge_images_for_blind_model', lambda text, *_a, **_kw: text)

    if route in ('steer', 'queue', 'interrupt'):
        session.update(status='running', proc=_Proc())
    if route == 'steer':
        session.update(provider='claude', mode='B', proc=_Proc(), process_alive=True)
    if route == 'question':
        session.update(waiting_for_question=True, pending_questions=[{'question_id': 'test-question'}])
        ar._maybe_notify_spawner(session, 'The child is still waiting')
        assert child.store.recover_sources() == 0

    def cold_launch(_pid, prompt, **options):
        assert options['reuse_session_id'] == SID and options['notify_session'] == ''
        write(None, prompt)
        ar.agent_sessions[SID] = dict(old_session, _notify_session='', _delegation_turn=2)
        return SID

    if route in ('revive', 'job-evicted'):
        ar.agent_sessions.pop(SID)
        monkeypatch.setattr(ar, '_load_agent_log', lambda *_a, **_kw: original_log)
        monkeypatch.setattr(ar, '_dispatch_agent_internal', cold_launch)
    if route == 'revive':
        result = ar._revive_parent_for_delegation(PID, SID, MESSAGE, child.project)
        assert result['revived']
    elif route in ('job', 'job-evicted'):
        monkeypatch.setattr(ar, '_unregister_process', lambda *_: None)
        ar._job_on_complete({'pid': 90, 'session_id': SID, 'project_id': PID, 'job_id': 'test-job',
                             'exit_code': 0, 'timed_out': False, 'duration_s': 1,
                             'command': 'test command', 'log_path': 'test.log', 'tail': MESSAGE})
        assert child.drain(child.store) == 2
    else:
        endpoint = {'steer': 'send', 'queue': 'send', 'question': 'followup'}.get(route, route)
        response = child.client.post(f'/api/project/{PID}/agent/{endpoint}',
                                     json={'session_id': SID, 'message': MESSAGE})
        assert response.status_code == 200, response.get_json()
        if route == 'steer':
            assert response.get_json()['route'] == 'steer'
        if route == 'queue':
            assert response.get_json()['route'] == 'queue'
            delivered.extend(session['pending_followups'])
    assert delivered and MESSAGE in delivered[0]
    ar._maybe_notify_spawner(ar.agent_sessions[SID], 'Reply to the later input')

    # A new process can read a launch row that still names its original Desk
    # owner. Neither replaying that completion nor backfilling it can replace
    # the durable redirection or put any child text in the Desk thread.
    reopened = DeliveryStore(child.store.path)
    monkeypatch.setattr(ar, '_delivery_store', reopened)
    ar.agent_sessions.clear()
    stale = callback_payload(old_session, 'Reply to the later input', FIRST)
    ar._maybe_notify_spawner(old_session, stale['summary'])
    assert reopened.committed_payload(FIRST, PID, owner.sink) is None
    assert reopened.recover_outbox([dict(original_log[0], status='completed', delegation_completion=stale)], PID) == 0
    response = child.client.post(f'/api/project/{PID}/agent/delegation/inbox', json={
        'event_id': FIRST, 'parent_session_id': owner.sink, 'payload': stale})
    assert response.status_code == 403
    assert child.drain(reopened) == 2
    assert child.drain(reopened) == 0
    cards = [t for t in child.thread(owner) if t.get('dispatch')]
    assert [c['role'] for c in cards] == ['dispatch', 'dispatch_result']
    assert cards[-1]['text'] == launch.REDIRECT_NOTICE
    assert cards[-1]['dispatch']['status'] == launch.REDIRECTED


@pytest.mark.parametrize('kind', ['campaign', 'storyboard', 'article', 'agent'])
@pytest.mark.parametrize('omit_card', [False, True])
def test_fixed_notice_marks_all_owners_and_recovers_missing_card(child, monkeypatch, kind, omit_card):
    owner, session = child.start(kind, omit_card=omit_card)
    assert launch.redirect_live(child.store, session)
    session['task'] = MESSAGE
    if omit_card:
        ar.agent_sessions.clear()
        monkeypatch.setattr(ar, '_load_agent_log', lambda *_a, **_kw: [])
    reopened = DeliveryStore(child.store.path)
    monkeypatch.setattr(ar, '_delivery_store', reopened)
    assert child.drain(reopened) == 2
    assert child.drain(reopened) == 0
    cards = [t for t in child.thread(owner) if t.get('dispatch')]
    assert [c['role'] for c in cards] == ['dispatch', 'dispatch_result']
    assert cards[-1]['text'] == launch.REDIRECT_NOTICE
    assert MESSAGE not in json.dumps(cards)


def test_send_keeps_the_input_out_of_the_child_when_revocation_cannot_commit(child, monkeypatch):
    owner, session = child.start()
    session.update(status='running', proc=_Proc())
    monkeypatch.setattr(ar._mid_turn_send, 'provider_mode_b_kind', lambda _: 'none')

    def fail(*_a, **_kw):
        raise OSError('test storage unavailable')

    monkeypatch.setattr(child.store, 'record_completion_source', fail)
    response = child.client.post(f'/api/project/{PID}/agent/send',
                                 json={'session_id': SID, 'message': MESSAGE})
    assert response.status_code == 503
    assert 'pending_followups' not in session
    assert session['_notify_session'] == owner.sink
    assert MESSAGE not in json.dumps(session['log_lines'])


@pytest.mark.parametrize('crash', [False, True])
def test_original_completion_is_recovered_and_delivered_once(child, monkeypatch, crash):
    owner, session = child.start(omit_card=crash)
    with monkeypatch.context() as m:
        if crash:
            def fault(*_a, **_kw):
                raise OSError('test interruption after writing the completion source')
            m.setattr(child.store, 'enqueue_outcome', fault)
        ar._maybe_notify_spawner(session, 'Original reply')
    if not crash:
        # A message after completion cannot take the original result away.
        assert launch.redirect_live(child.store, session)
    ar.agent_sessions.clear()
    reopened = DeliveryStore(child.store.path)
    monkeypatch.setattr(ar, '_delivery_store', reopened)
    assert child.drain(reopened) == 2
    assert child.drain(reopened) == 0
    cards = [t for t in child.thread(owner) if t.get('dispatch')]
    assert [c['role'] for c in cards] == ['dispatch', 'dispatch_result']
    assert cards[-1]['text'] == 'Original reply'


def test_completed_dispatch_recovers_its_card_after_the_child_chat_changes(child, monkeypatch):
    owner, session = child.start(omit_card=True)
    ar._maybe_notify_spawner(session, 'Original reply')
    assert launch.redirect_live(child.store, session)
    original_log = ar._load_agent_log(PID)[0]
    ar.agent_sessions.clear()
    monkeypatch.setattr(ar, '_load_agent_log', lambda *_a, **_kw: [
        dict(original_log, task=MESSAGE, spawned_by_session_id='')])
    reopened = DeliveryStore(child.store.path)
    monkeypatch.setattr(ar, '_delivery_store', reopened)
    assert child.drain(reopened) == 2
    cards = child.thread(owner)
    assert [t['text'] for t in cards] == ['Build the page', 'Original reply']
