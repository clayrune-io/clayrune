import json
from types import SimpleNamespace
import threading

from mc import midturn_rollover, split_send, split_send_rollover
from mc.blueprints import agent_routes, split_send_routes


def test_rollover_moves_waiting_steer_to_new_process_by_a_new_wire_id(monkeypatch, tmp_path):
    lock = threading.RLock()
    old, replacement = object(), object()
    session = {'proc': old, 'project_id': 'p', 'session_id': 'parent', 'provider': 'claude'}
    msg = split_send.track(session, 'wait for me', 'steer', 'wait for me')
    item = session['_split_waiting'][msg.message_id]
    item['state'] = 'waiting'
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(agent_routes, 'get_manager', lambda project: SimpleNamespace(lock=lock))
    monkeypatch.setattr(midturn_rollover, 'enabled', lambda: True)
    midturn_rollover.note_user_message(session, msg, mid_turn=True)
    sent, done = [], threading.Event()

    def write(proc, payload, **kwargs):
        frame = json.loads(payload)
        sent.append((proc, frame))
        if frame['type'] == 'control_request':
            split_send_routes.observe(session, old, {'type': 'command_lifecycle',
                'command_uuid': msg.message_id, 'state': 'cancelled'})
        return {'ack': 'written'}

    def roll():
        assert 'wait for me' not in midturn_rollover.build_state_block(session, tmp_path)
        session['proc'] = replacement
        split_send_rollover.replay(agent_routes, split_send_routes, session, replacement)
        done.set()

    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', write)
    assert split_send_rollover.park_for_roll(agent_routes, split_send_routes, session, old, roll)
    assert done.wait(3)
    assert [proc for proc, _ in sent] == [old, replacement]
    packet = sent[-1][1]
    assert packet['message']['content'] == msg and packet['uuid'] != msg.message_id
    split_send_routes.observe(session, replacement, {'type': 'command_lifecycle',
        'command_uuid': packet['uuid'], 'state': 'queued'})
    assert split_send.waiting(session, item)


def test_old_claude_never_exposes_withdrawal():
    proc = object()
    session = {'proc': proc}
    split_send.flow_event(session, proc, {'type': 'system', 'subtype': 'init', 'version': '2.1.357'})
    assert not split_send.eligible(session, 'steer')
    split_send.flow_event(session, proc, {'type': 'system', 'subtype': 'init', 'version': '2.1.358'})
    assert split_send.eligible(session, 'steer')
    session['proc'] = object()
    assert not split_send.eligible(session, 'steer')


def test_proven_replay_write_failure_keeps_the_prompt_available(monkeypatch, tmp_path):
    lock = threading.RLock()
    proc = object()
    session = {'proc': proc, 'project_id': 'p', 'session_id': 'parent'}
    msg = split_send.track(session, 'keep this prompt', 'steer', 'keep this prompt')
    item = session['_split_waiting'][msg.message_id]
    item['state'] = 'parked'
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(agent_routes, 'get_manager', lambda project: SimpleNamespace(lock=lock))
    monkeypatch.setattr(agent_routes, '_bounded_stdin_write', lambda *a, **k: {'ack': 'failed'})
    monkeypatch.setattr(midturn_rollover, 'enabled', lambda: True)
    store = split_send_routes._store()
    record = split_send.record_for(session, msg.message_id, item, '')
    store.save('p', dict(record, phase='parked'))
    split_send_rollover.replay(agent_routes, split_send_routes, session, proc)
    assert split_send.waiting(session, item)
    assert store.get('p', msg.message_id)['phase'] == 'parked'
    assert not session.get('_mt_unanswered_msgs')
