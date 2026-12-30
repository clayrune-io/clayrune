from types import SimpleNamespace
import json
import threading

import pytest
from flask import Flask

from mc import midturn_rollover, off_record, split_send
from mc.agent_mail_conversation_line import conversation_label
from mc.agent_runtime import _last_real_error_line
from mc.blueprints import agent_routes, split_send_routes as routes
from mc import human_only_gate
from mc.memory import _habit_source_statements, _render_log_lines_as_transcript
from mc.triggered_turns import user_turn_line


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setattr(human_only_gate, 'refuse_non_human', lambda action: None)
    monkeypatch.setattr(routes, 'refuse_non_human_reader', lambda action: None)
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})
    monkeypatch.setattr(split_send, 'TIMEOUT', 0.25)
    monkeypatch.setattr(midturn_rollover, 'enabled', lambda: True)
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    lock = threading.RLock()
    monkeypatch.setattr(agent_routes, 'get_manager', lambda project: SimpleNamespace(lock=lock))
    session = {'session_id': 'parent', 'project_id': 'test', 'provider': 'claude',
               'model': 'haiku', 'requested_effort': 'low', 'proc': object(),
               'claude_session_id': 'native', 'log_lines': [], 'task': 'Parent task',
               'character': {'name': 'dave', 'scope': 'global'}}
    monkeypatch.setattr(agent_routes, 'agent_sessions', {'parent': session})
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(routes.bp)
    launched = []

    def launch(project, task, **opts):
        launched.append((project, task, opts))
        return opts['reuse_session_id']

    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal', launch)
    url = '/api/project/test/agent/split-send/parent'
    return SimpleNamespace(session=session, app=app, url=url, launched=launched)


def waiting(h, text='exact prompt\n\n[Screenshot: C:/uploads/image.png]', route='steer'):
    msg = split_send.track(h.session, text, route)
    midturn_rollover.note_user_message(h.session, msg, mid_turn=True)
    if route == 'queue':
        h.session.setdefault('pending_followups', []).append(msg)
    else:
        lifecycle(h, msg, 'queued')
    return msg


def lifecycle(h, message, state):
    routes.observe(h.session, h.session['proc'], {
        'type': 'command_lifecycle', 'command_uuid': message.message_id, 'state': state,
    })


def post(h, message, action='move'):
    return h.app.test_client().post(h.url, json={'id': message.message_id, 'action': action}).get_json()


@pytest.mark.parametrize('label,framed', [('Ron', True), ('[queued] Ron', False)])
def test_tracked_user_line_is_identical_for_existing_readers(monkeypatch, label, framed):
    from mc import state

    monkeypatch.setitem(state.CONFIG, 'user_name', 'Ron')
    text = 'Please check the attachment markers before sending.'
    ordinary = user_turn_line(label, text, framed=framed)
    tracked = split_send.bind_line(
        user_turn_line(label, text, framed=framed), split_send.WaitingMessage(text))
    assert isinstance(tracked, split_send.SplitUserTurnLine)
    assert tracked.encode('utf-8') == ordinary.encode('utf-8')
    assert json.loads(json.dumps(tracked)) == ordinary
    tracked_session = {'log_lines': [tracked], 'task': 'Older conversation topic'}
    plain_session = dict(tracked_session, log_lines=[ordinary])
    assert _habit_source_statements(tracked_session) == _habit_source_statements(plain_session)
    if framed:
        assert _habit_source_statements(tracked_session) == [text]
    assert conversation_label(tracked_session, 's1') == conversation_label(plain_session, 's1') == text
    error = 'Provider failed to open the connection'
    assert _last_real_error_line(f'{error}\n{tracked}') == _last_real_error_line(f'{error}\n{ordinary}')
    if framed:
        assert _last_real_error_line(f'{error}\n{tracked}') == error
    assert _render_log_lines_as_transcript([tracked]) == _render_log_lines_as_transcript([ordinary])


@pytest.mark.parametrize('signal', ['reply', 'lifecycle'])
def test_move_with_either_withdrawal_proof(harness, monkeypatch, signal):
    h = harness
    msg = waiting(h)
    keep = waiting(h, str(msg))

    def write(proc, data, **opts):
        packet = json.loads(data)
        assert packet['request']['message_uuid'] == msg.message_id
        saved = routes._store().get('test', msg.message_id)
        assert saved['text'] == msg and saved['parent'] == 'parent'
        if signal == 'lifecycle':
            lifecycle(h, msg, 'cancelled')
        else:
            routes.observe(h.session, proc, {'type': 'control_response', 'response': {
                'subtype': 'success', 'request_id': packet['request_id'],
                'response': {'cancelled': True, 'message_uuid': msg.message_id},
            }})

    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', write)
    moved = post(h, msg)
    assert moved['phase'] == 'moved'
    assert post(h, msg)['child'] == moved['child']
    assert len(h.launched) == 1
    _, task, opts = h.launched[0]
    assert opts['display_task'] == msg and task.endswith(msg)
    assert 'Parent task' in task and opts['notify_session'] == 'parent'
    assert opts['model_override'] == 'haiku' and opts['character'] == 'global:dave'
    assert opts['trigger_type'] == 'manual' and opts['effort_override'] == 'low'
    assert [entry['message_id'] for entry in h.session['_mt_unanswered_msgs']] == [keep.message_id]


@pytest.mark.parametrize('signal,phase', [('started', 'picked_up'), ('false', 'unconfirmed'), ('lost_both', 'unconfirmed')])
def test_unconfirmed_or_picked_up_does_not_launch(harness, monkeypatch, signal, phase):
    h = harness
    msg = waiting(h)

    def write(proc, data, **opts):
        if signal == 'started':
            lifecycle(h, msg, 'started')
        if signal == 'false':
            routes.observe(h.session, proc, {'type': 'control_response', 'response': {
                'subtype': 'success', 'request_id': json.loads(data)['request_id'],
                'response': {'cancelled': False},
            }})

    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', write)
    assert post(h, msg)['phase'] == phase
    assert h.launched == []
    assert routes._store().get('test', msg.message_id)['text'] == msg


def test_late_evidence_and_saved_restart(harness, monkeypatch):
    h = harness
    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', lambda *a, **k: None)
    msg = waiting(h)
    assert post(h, msg)['phase'] == 'unconfirmed'
    agent_routes.agent_sessions.clear()
    assert h.app.test_client().get(h.url).get_json()['items'][0]['phase'] == 'unconfirmed'
    h.session = {'project_id': 'test', 'session_id': 'parent', 'claude_session_id': 'native', 'proc': object()}
    agent_routes.agent_sessions['parent'] = h.session
    lifecycle(h, msg, 'cancelled')
    assert h.app.test_client().get(h.url).get_json()['items'][0]['phase'] == 'withdrawn'
    assert h.launched == []
    assert post(h, msg, 'retry')['phase'] == 'moved'


def test_leave_then_late_withdrawal_preserves_draft(harness, monkeypatch):
    h = harness
    msg = waiting(h)
    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', lambda *a, **k: None)
    assert post(h, msg)['phase'] == 'unconfirmed'
    assert post(h, msg, 'leave')['phase'] == 'left'
    lifecycle(h, msg, 'cancelled')
    assert post(h, msg)['phase'] == 'left_withdrawn'
    assert h.launched == []


def test_explicit_anyway_is_the_only_unconfirmed_action_that_launches(harness, monkeypatch):
    h = harness
    msg = waiting(h)
    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', lambda *a, **k: None)
    assert post(h, msg)['phase'] == 'unconfirmed'
    assert post(h, msg, 'retry')['phase'] == 'unconfirmed'
    assert not h.launched
    assert post(h, msg, 'anyway')['phase'] == 'moved'
    assert post(h, msg, 'anyway')['phase'] == 'moved'
    assert len(h.launched) == 1


def test_vendor_duplicate_text_moves_only_selected_queue_entry(harness, monkeypatch):
    h = harness
    h.session.update(provider='codex', model='gpt-6')
    first = waiting(h, 'identical', 'queue')
    moved = waiting(h, 'identical', 'queue')
    last = waiting(h, 'last', 'queue')
    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', lambda *a, **k: pytest.fail('vendor wrote to stdin'))
    assert post(h, moved)['phase'] == 'moved'
    assert [m.message_id for m in h.session['pending_followups']] == [first.message_id, last.message_id]
    assert h.launched[0][2]['provider_override'] == 'codex'


def test_double_click_reserves_one_launch(harness, monkeypatch):
    h = harness
    msg = waiting(h, route='queue')
    entered = threading.Event()
    release = threading.Event()
    original = agent_routes._dispatch_agent_internal

    def launch(*args, **opts):
        entered.set()
        assert release.wait(3)
        return original(*args, **opts)

    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal', launch)
    result = []
    thread = threading.Thread(target=lambda: result.append(post(h, msg)))
    thread.start()
    try:
        assert entered.wait(3)
        assert post(h, msg)['phase'] == 'launching'
    finally:
        release.set()
        thread.join(3)
    assert result[0]['phase'] == 'moved' and len(h.launched) == 1


@pytest.mark.parametrize('entered,phase', [(False, 'retry'), (True, 'launch_unknown')])
def test_launch_failure_only_retries_if_no_child_could_start(harness, monkeypatch, entered, phase):
    h = harness
    msg = waiting(h, route='queue')
    original = agent_routes._dispatch_agent_internal

    @split_send.watch_spawn
    def launch(**kwargs):
        raise RuntimeError('connection dropped after launch')

    def failure(project, task, **kwargs):
        if entered:
            return launch(session_id=kwargs['reuse_session_id'])
        raise ValueError('model refused before launch')

    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal', failure)
    assert post(h, msg)['phase'] == phase
    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal', original)
    assert post(h, msg, 'retry')['phase'] == ('moved' if not entered else phase)


def test_result_returns_once_after_a_question(harness, monkeypatch):
    h = harness
    moved = post(h, waiting(h, route='queue'))
    msg_id = moved['id']
    child = {'session_id': moved['child'], 'project_id': 'test', 'source': split_send.SOURCE,
             'trigger_id': msg_id, '_notify_session': 'parent', 'waiting_for_question': True}
    receipts = []
    monkeypatch.setattr(agent_routes, '_notify_agent_spawner', lambda *args: receipts.append(args) or True)
    monkeypatch.setattr(agent_routes._question_callback, 'notify_spawner_of_question', lambda *args: None)
    agent_routes._maybe_notify_spawner(child, 'question')
    assert not routes._store().get('test', msg_id).get('returned')
    child['waiting_for_question'] = False
    agent_routes._maybe_notify_spawner(child, 'answer')
    agent_routes._maybe_notify_spawner(child, 'answer')
    assert len(receipts) == 1 and receipts[0][1::2] == ('parent', 'answer')
    assert routes._store().get('test', msg_id)['returned'] is True


def test_agent_refusal_runs_before_move(harness, monkeypatch):
    h = harness
    monkeypatch.setattr(human_only_gate, 'refuse_non_human', lambda action: ('agent caller', 403))
    msg = waiting(h, route='queue')
    response = h.app.test_client().post(h.url, json={'id': msg.message_id})
    assert response.status_code == 403 and h.session['pending_followups'] == [msg]
