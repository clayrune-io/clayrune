from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from mc import lead_checkin as checkin, lead_checkin_settings as prefs, lead_conversation, memory, off_record
from mc.blueprints import agent_routes as ar
from mc.core import TimestampedLines
from mc.lead_checkin_store import Checkins
from mc.project_ledger import Ledger, fact


@pytest.fixture
def checkin_project(tmp_path, monkeypatch):
    project = dict(id='checkins', project_path=str(tmp_path / 'workspace'),
                   default_character='global:guide', checkin_enabled=True, checkin_channel='chat')
    lead = dict(project_id=project['id'], session_id='lead', trigger_type='manual', source='ui',
                character={'scope': 'global', 'name': 'guide'}, status='completed',
                provider='claude', claude_session_id='native', task='Project discussion',
                log_lines=TimestampedLines(['Previous visible exchange']))
    Path(project['project_path']).mkdir()
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})
    monkeypatch.setattr(ar, '_APP_DIR', tmp_path)
    monkeypatch.setattr(ar, 'agent_sessions', {'lead': lead})
    manager = SimpleNamespace(lock=RLock())
    monkeypatch.setattr(ar, 'get_manager', lambda _: manager)
    monkeypatch.setattr(ar, '_load_agent_log', lambda *a, **k: [])
    monkeypatch.setattr(ar, '_isolated_resume_kwargs', lambda *a, **k: {})
    monkeypatch.setattr(prefs, 'capability', lambda *a, **kw: prefs.Capability('claude', email_reason='held'))
    return tmp_path / 'projects', project, lead


@pytest.fixture
def send_client(checkin_project, monkeypatch):
    root, project, _ = checkin_project
    monkeypatch.setattr(ar, 'DATA_DIR', root)
    monkeypatch.setattr(ar, 'load_project', lambda _: project)
    monkeypatch.setattr(ar, '_allowance_refusal', lambda *a, **kw: '')
    monkeypatch.setattr(ar, '_log_agent_activity', Mock())
    monkeypatch.setattr(ar, '_unregister_process', Mock())
    monkeypatch.setattr(ar, '_allocate_delegation_turn', Mock())
    monkeypatch.setattr(ar, '_log_agent_dispatch_pending', Mock())
    monkeypatch.setattr(ar, '_write_usage_breakdown_turn_start_checkpoint', Mock())
    monkeypatch.setattr('mc.project_ledger.observe_user_turn', Mock())
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(ar.bp)
    return app.test_client()


def preempted_slots(root, project):
    store = Checkins(root, project['id'])
    with sqlite3.connect(store.path) as db:
        return db.execute('SELECT slot FROM preempted_slots ORDER BY slot').fetchall()


def at(hour):
    return datetime(2026, 12, 9, hour).astimezone()


def item(now, *, kind='job_exited', status='job_exit_pending_delivery', sid='source'):
    return {**fact(kind, 'one', (now - timedelta(hours=25)).isoformat(), sid),
            'open': True, 'status': status}


def test_tick_uses_local_waking_slots_and_starts_only_once(checkin_project, monkeypatch):
    root, project, lead = checkin_project
    now = at(8)
    launches = []
    monkeypatch.setattr(checkin, 'current_ledger', lambda *a, **kw: {'entries': [item(now)]})

    def launch(pid, task, **kw):
        launches.append((pid, task, kw))
        turn = kw['session_metadata'][checkin.TURN]
        assert turn['history'] == ['Previous visible exchange']
        assert turn['loops'] == {'1': 'job_exited:one'}
        assert kw['reuse_session_id'] == 'lead' and kw['resume_id'] == 'native'
        assert kw['trigger_type'] == 'schedule' and kw['force_mode_a']
        assert kw['source'] == lead['source']
        return 'lead'

    monkeypatch.setattr(ar, '_dispatch_agent_internal', launch)
    assert checkin.fire(project, at(7), root) == 'off'
    assert checkin.fire({**project, 'default_character': ''}, now, root) == 'off'
    assert checkin.fire(project, now, root) == 'started'
    assert checkin.fire(project, at(10), root) == 'not-due'
    assert checkin.fire(project, at(11), root) == 'started'
    assert checkin.fire(project, at(20), root) == 'off'
    assert len(launches) == 2
    assert lead_conversation.select(lead_conversation.link_path(root, project['id']),
                                    project, [lead])[0] == 'lead'


def test_busy_and_quiet_ticks_never_spawn(checkin_project, monkeypatch):
    root, project, lead = checkin_project
    monkeypatch.setattr(checkin, 'current_ledger', lambda *a, **kw: {'entries': []})
    monkeypatch.setattr(ar, '_dispatch_agent_internal',
                        lambda *a, **kw: pytest.fail('quiet or busy tick spawned a child'))
    lead['status'] = 'running'
    assert checkin.fire(project, at(8), root) == 'busy'
    lead['status'] = 'completed'
    assert checkin.fire(project, at(9), root) == 'not-due'
    assert checkin.fire(project, at(11), root) == 'quiet'
    link = lead_conversation.link_path(root, project['id'])
    lead_conversation.save_link(link, project, 'lead')
    ar.agent_sessions['alias'] = {**lead, 'session_id': 'alias', 'status': 'running'}
    assert checkin.fire(project, at(14), root) == 'busy'
    assert lead['log_lines'] == ['Previous visible exchange']


@pytest.mark.parametrize('already_exited', [False, True])
def test_human_send_cancels_preparing_slot(checkin_project, send_client, monkeypatch, already_exited):
    root, project, lead = checkin_project
    old_proc = Mock(pid=71)
    old_proc.poll.return_value = None
    lead.update(status='idle', mode='B', proc=old_proc, process_alive=True)
    monkeypatch.setattr(ar, '_bounded_stdin_close', Mock())
    monkeypatch.setattr(ar, '_kill_agent_proc', Mock())
    monkeypatch.setattr(ar, '_auto_fresh_trigger', lambda *a, **kw: (None, 0))
    monkeypatch.setattr(ar, '_resume_is_fragile', lambda *a: False)
    monkeypatch.setattr(ar, '_resume_unresumable', lambda *a: False)
    monkeypatch.setattr(ar, '_fragile_resume_target', lambda *a: False)
    monkeypatch.setattr(ar, '_resolve_claude', lambda: 'claude')
    monkeypatch.setattr(ar, '_build_claude_flags', lambda *a, **kw: [])
    monkeypatch.setattr(ar, '_respawn_sysprompt_args', lambda *a: ([], None))
    monkeypatch.setattr(ar._mail_continuation, 'run_followup', lambda fn: fn())
    new_proc = Mock(pid=72)
    monkeypatch.setattr(ar, 'spawn_engine_proc', Mock(return_value=new_proc))
    monkeypatch.setattr(ar, '_register_process', Mock())
    monkeypatch.setattr(ar, '_hide_windows_delayed', Mock())
    monkeypatch.setattr(ar, '_read_agent_stream_b', Mock())
    monkeypatch.setattr(ar, '_bounded_stdin_write', Mock())
    monkeypatch.setattr(checkin, 'current_ledger', lambda *a, **kw: {'entries': [item(at(8))]})
    dispatch = Mock(return_value='lead')
    monkeypatch.setattr(ar, '_dispatch_agent_internal', dispatch)

    assert checkin.fire(project, at(8), root) == 'closing-idle-child'
    if already_exited:
        old_proc.poll.return_value = 0
    reply = send_client.post('/api/project/checkins/agent/send', headers={'Origin': 'http://localhost'},
                             json={'session_id': 'lead', 'message': 'My next question'})

    assert reply.status_code == 200 and reply.json['session_id'] == 'lead'
    assert ar._kill_agent_proc.call_count == (0 if already_exited else 1)
    assert ar.spawn_engine_proc.call_args.args[0][:3] == ['claude', '-r', 'native']
    assert ar._bounded_stdin_write.call_args.args[0] is new_proc
    assert 'My next question' in ar._bounded_stdin_write.call_args.args[1]
    assert ar.agent_sessions['lead']['_turn_owner'] == 'human'
    assert preempted_slots(root, project) == [(checkin.slot(at(8), prefs.settings(project)),)]
    assert checkin.fire(project, at(8), root) == 'not-due'
    dispatch.assert_not_called()


@pytest.mark.parametrize('endpoint', ['send', 'followup'])
def test_human_preempts_running_checkin_and_delivers_attended(
        checkin_project, send_client, monkeypatch, endpoint):
    root, project, lead = checkin_project
    project['checkin_channel'] = 'both'
    lead.update(provider='codex', claude_session_id='', provider_session_id='native', mode='A')
    old_proc = Mock(pid=71)
    old_proc.poll.return_value = None
    decision = '{"ref":"1","text":"Please approve the restart.","blocking":true}'
    monkeypatch.setattr(prefs, 'capability', lambda *a, **kw: prefs.Capability('codex'))
    monkeypatch.setattr(checkin, 'current_ledger', lambda *a, **kw: {'entries': [item(at(8))]})

    def start(pid, task, **kw):
        lead.update(kw['session_metadata'], status='running', proc=old_proc,
                    log_lines=TimestampedLines([task, decision]),
                    trigger_type='schedule', trigger_id=lead_conversation.CHECKIN_TRIGGER)
        return 'lead'

    dispatch = Mock(side_effect=start)
    monkeypatch.setattr(ar, '_dispatch_agent_internal', dispatch)
    monkeypatch.setattr(ar, '_kill_agent_proc', Mock())
    monkeypatch.setattr(ar._native_followup_context, 'refresh_stash', Mock())
    monkeypatch.setattr(ar._native_followup_context, 'message_for_turn', lambda p, s, text: text)
    monkeypatch.setattr(ar, '_mode_a_token_rollover', lambda *a: a[-1])
    write = Mock()
    monkeypatch.setattr(ar._agent_runtime, 'get_runtime', lambda _: SimpleNamespace(write_followup=write))
    mail = Mock()
    monkeypatch.setattr(checkin, '_send', mail)
    assert checkin.fire(project, at(8), root) == 'started'

    reply = send_client.post(f'/api/project/checkins/agent/{endpoint}',
                             headers={'Origin': 'http://localhost'},
                             json={'session_id': 'lead', 'message': 'My next question', 'send_mode': 'queue'})

    assert reply.status_code == 200 and reply.json['session_id'] == 'lead'
    ar._kill_agent_proc.assert_called_once_with(old_proc)
    handle, provider_prompt = write.call_args.args
    human = ar.agent_sessions['lead']
    assert handle.session_dict is human and human is not lead
    assert handle.mc_session_id == 'lead' and human['provider_session_id'] == 'native'
    assert human['trigger_type'] == 'manual' and human['_turn_owner'] == 'human'
    assert provider_prompt.endswith('My next question')
    assert len(human['log_lines']) == 2
    assert human['log_lines'][0] == 'Previous visible exchange'
    assert human['log_lines'][1].rstrip().endswith('My next question')
    assert not ar._session_owned_by(lead, old_proc)
    checkin.complete(lead, decision, root, at(8))  # Retiring reader had already buffered a result.
    assert not Checkins(root, project['id']).history('lead')
    human.update(status='completed')
    checkin._mail_window(root, project, at(9))
    mail.assert_not_called()
    assert preempted_slots(root, project) == [(checkin.slot(at(8), prefs.settings(project)),)]
    assert checkin.fire(project, at(8), root) == 'not-due'
    assert checkin.fire(project, at(11), root) == 'started'
    assert dispatch.call_count == 2


@pytest.mark.parametrize('resume_id, expected_flags', [('native', ['-r', 'native']), ('', [])])
def test_human_preempts_claude_before_native_init(
        checkin_project, send_client, monkeypatch, resume_id, expected_flags):
    _, project, lead = checkin_project
    old_proc = Mock(pid=71)
    old_proc.poll.return_value = None
    lead.update(mode='A', proc=old_proc, status='running', trigger_type='schedule',
                claude_session_id='', _resume_id=resume_id)
    lead[checkin.TURN] = dict(
        slot=('test', checkin.slot(at(8), prefs.settings(project))),
        history=lead['log_lines'], title=lead['task'])
    monkeypatch.setattr(ar, '_kill_agent_proc', Mock())
    monkeypatch.setattr(ar, '_auto_fresh_trigger', lambda *a, **kw: (None, 0))
    monkeypatch.setattr(ar, '_resume_unresumable', lambda *a: False)
    monkeypatch.setattr(ar, '_fragile_resume_target', lambda *a: False)
    monkeypatch.setattr(ar, '_fresh_context_for', lambda *a: 'Attended lead context')
    monkeypatch.setattr(ar, '_sysprompt_file_args', lambda *a: ([], None))
    monkeypatch.setattr(ar, '_respawn_sysprompt_args', lambda *a: ([], None))
    monkeypatch.setattr(ar, '_resolve_claude', lambda: 'claude')
    monkeypatch.setattr(ar, '_build_claude_flags', lambda *a, **kw: [])
    monkeypatch.setattr(ar, '_register_process', Mock())
    monkeypatch.setattr(ar, '_hide_windows_delayed', Mock())
    monkeypatch.setattr(ar, '_read_agent_stream', Mock())
    monkeypatch.setattr(ar._mail_continuation, 'run_followup', lambda fn: fn())
    spawn = Mock(return_value=Mock(pid=72))
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)

    reply = send_client.post('/api/project/checkins/agent/send', headers={'Origin': 'http://localhost'},
                             json={'session_id': 'lead', 'message': 'My next question'})

    assert reply.status_code == 200 and reply.json['session_id'] == 'lead'
    cmd = spawn.call_args.args[0]
    assert cmd[1:cmd.index('-p')] == expected_flags
    assert cmd[cmd.index('-p') + 1].endswith('My next question')
    assert ar.agent_sessions['lead']['trigger_type'] == 'manual'


@pytest.mark.parametrize('endpoint', ['send', 'followup'])
@pytest.mark.parametrize('state', [checkin.PREPARING, checkin.TURN])
def test_agent_send_still_refused(checkin_project, send_client, monkeypatch, endpoint, state):
    _, _, lead = checkin_project
    lead[state] = True
    monkeypatch.setattr(ar, '_kill_agent_proc', Mock())
    reply = send_client.post(f'/api/project/checkins/agent/{endpoint}',
                             json={'session_id': 'lead', 'message': 'Agent follow-up', 'source': 'ui'})
    assert reply.status_code == 409
    assert lead[state] is True
    ar._kill_agent_proc.assert_not_called()


def test_history_window_counts_only_rendered_turns(tmp_path, monkeypatch):
    transcript = tmp_path / 'lead.jsonl'

    def user(text, timestamp):
        return dict(type='user', message={'role': 'user', 'content': text}, timestamp=timestamp)

    def assistant(text, timestamp):
        return dict(type='assistant', message={'content': [{'type': 'text', 'text': text}]},
                    timestamp=timestamp)

    records = [user('Earlier question', '1'), assistant('Earlier answer', '2')]
    for i in range(160):
        records.extend([user(f'{checkin.MARKER}\n{checkin.DIRECTIVE}', str(i)), assistant('{}', str(i))])
    records.extend([user('Latest question', '3'), assistant('Latest answer', '4'),
                    user('<system-reminder>Background notice</system-reminder>', '5')])
    transcript.write_text('\n'.join(map(json.dumps, records)), encoding='utf-8')
    monkeypatch.setattr(ar, '_find_transcript_file', lambda *a: transcript)
    monkeypatch.setattr(ar, '_parse_transcript_messages', memory._parse_transcript_messages)

    lines, ts = ar._transcript_buffer_lines_and_ts(str(tmp_path), 'native', 'User', max_messages=3)
    assert len(lines) == 3 and lines[0] == 'Earlier answer'
    assert lines[1].rstrip().endswith('Latest question') and lines[2] == 'Latest answer'
    assert ts == ['2', '3', '4']
    notice_lines, notice_ts = ar._transcript_buffer_lines_and_ts(
        str(tmp_path), 'native', 'User', max_messages=3, show_cutoff=True)
    assert '1 of 4' in notice_lines[0]
    assert notice_lines[1:] == lines and notice_ts == [None, *ts]


def test_quiet_completion_and_reconstruction_hide_checkin_internals(checkin_project):
    root, project, lead = checkin_project
    lead[checkin.TURN] = {'history': TimestampedLines(['Prior']), 'loops': {'1': 'one'},
                          'title': lead['task'], 'channel': 'chat'}
    lead['log_lines'] = TimestampedLines(['Quiet internal work', '{}'])
    assert checkin.visible_lines(lead) == ['Prior']
    checkin.complete(lead, '{}', root, at(8))
    assert lead['log_lines'] == ['Prior']
    assert not Checkins(root, project['id']).history('lead')
    assert list(checkin.display_turns([
        ('user', 'Earlier question', 1), ('assistant', 'Earlier answer', 2),
        ('user', checkin.MARKER + '\n' + checkin.DIRECTIVE, 3), ('assistant', '{}', 4),
        ('user', 'Another question', 5), ('assistant', 'Another answer', 6),
    ])) == [('user', 'Earlier question', 1), ('assistant', 'Earlier answer', 2),
           ('user', 'Another question', 5), ('assistant', 'Another answer', 6)]


def test_escalation_requires_four_hours_or_blocking_and_obeys_daily_cap(checkin_project):
    root, project, _ = checkin_project
    store = Checkins(root, project['id'])
    start = at(8)
    for key in ('unread', 'read', 'answered', 'blocks'):
        sid = 'other' if key == 'answered' else 'lead'
        assert store.record(key, sid, start.timestamp(), 'Please review.', key == 'blocks', True)
    loops = {'unread', 'read', 'answered', 'blocks'}
    assert [x['loop'] for x in store.pending(
        'lead', start, last_send=0, channel='both', open_loops=loops)] == ['blocks']
    after = start + timedelta(hours=4)
    assert store.may_mail(None, after, 'both', 3)
    assert [x['loop'] for x in store.pending(
        'lead', after, last_send=0, channel='both', open_loops=loops)] == ['blocks', 'unread', 'read']
    store.seen('lead', (start + timedelta(seconds=1)).timestamp())
    assert [x['loop'] for x in store.pending(
        'lead', after, last_send=0, channel='both', open_loops=loops)] == ['blocks']
    assert not store.pending('other', after, last_send=(start + timedelta(minutes=1)).timestamp(),
                             channel='both', open_loops=loops)
    day = start.date().isoformat()
    assert store.reserve_email('blocks', day, 1)
    assert not store.reserve_email('unread', day, 1)
    tomorrow = (start + timedelta(days=1)).date().isoformat()
    assert not store.reserve_email('blocks', tomorrow, 3)
    assert store.reserve_email('unread', tomorrow, 3)
    assert not store.may_mail('lead', after, 'both', 3)


def test_stored_off_record_source_cannot_start_a_turn(checkin_project, monkeypatch):
    root, project, _ = checkin_project
    now = at(8)
    Ledger(root, project['id']).write([fact('job_exited', 'one', (now - timedelta(hours=25)).isoformat(),
                                           'private', exit_code=1)])
    monkeypatch.setattr(off_record, 'snapshot', lambda: {'private': True})
    monkeypatch.setattr('mc.memory.read_continuity', lambda *a, **kw: {'by_owner': {}})
    monkeypatch.setattr(ar, '_dispatch_agent_internal',
                        lambda *a, **kw: pytest.fail('private work reached the lead'))
    assert checkin.fire(project, now, root) == 'quiet'


def test_settings_explain_missing_engine_capabilities(monkeypatch):
    project = {'default_character': 'global:guide', 'checkin_enabled': True}
    monkeypatch.setattr(prefs.characters, 'read_character', lambda *a, **k: {'engine': {'provider': 'gemini'}})
    monkeypatch.setitem(prefs.state.CONFIG, 'fence_unattended_enabled', True)
    assert 'OpenCode' in prefs.capability(project, 'opencode').checkin_reason
    monkeypatch.setitem(prefs.state.CONFIG, 'agent_mail_outbound_enabled', False)
    with pytest.raises(ValueError, match='Enable outbound Agent-mail'):
        prefs.validate(project, {'checkin_channel': 'email'})
    monkeypatch.setitem(prefs.state.CONFIG, 'agent_mail_outbound_enabled', True)
    assert prefs.capability(project) == prefs.Capability('gemini')
    prefs.validate(project, {'checkin_channel': 'email'})


def test_process_exit_publishes_one_visible_ask(checkin_project, monkeypatch):
    root, project, lead = checkin_project
    lead[checkin.TURN] = {'history': TimestampedLines(['Prior chat']), 'loops': {'1': 'one'},
                          'title': lead['task'], 'channel': 'both'}
    lead.update(trigger_type='schedule', trigger_id=lead_conversation.CHECKIN_TRIGGER)
    lead['proc'] = SimpleNamespace(poll=lambda: 0)
    lead['log_lines'] = TimestampedLines(['{"ref":"1","text":"Please approve the restart.","blocking":true}'])
    monkeypatch.setattr(ar, 'DATA_DIR', root)
    monkeypatch.setattr(ar, '_log_agent_completion_body', Mock())
    monkeypatch.setattr(ar, '_notify_spawner_unless_jobs_open', Mock())
    monkeypatch.setattr(ar._agent_shim_completion, 'begin', Mock())
    monkeypatch.setattr(ar._agent_shim_completion, 'ack', Mock())

    ar._log_agent_completion(lead)

    assert lead['trigger_type'] == 'manual'
    assert lead['log_lines'] == ['Prior chat', 'Please approve the restart.']
    assert Checkins(root, project['id']).history('lead')[0]['text'] == 'Please approve the restart.'


def test_mail_source_can_only_use_exact_saved_lead_internal_only(checkin_project, monkeypatch):
    from mc.agent_mail_target import outbound_source

    root, project, lead = checkin_project
    monkeypatch.setattr(ar, 'DATA_DIR', root)
    monkeypatch.setattr(ar, 'load_project', lambda _: project)
    monkeypatch.setattr(ar, '_load_agent_log', lambda *a, **k: [lead])
    live = ar.agent_sessions
    live.clear()
    path = lead_conversation.link_path(root, project['id'])
    lead_conversation.save_link(path, project, 'lead')
    assert outbound_source(project['id'], 'lead') is None
    assert outbound_source(project['id'], 'lead', durable_lead=True) == lead
    assert outbound_source(project['id'], 'other', durable_lead=True) is None
    live['lead'] = {**lead, 'trigger_type': 'schedule', 'trigger_id': lead_conversation.CHECKIN_TRIGGER}
    assert outbound_source(project['id'], 'lead') is None  # Scheduled turn cannot send its own nudge.


def test_dashboard_view_only_acknowledges_what_was_rendered(checkin_project, monkeypatch):
    from mc.blueprints.lead_checkin_routes import bp

    root, project, lead = checkin_project
    monkeypatch.setattr(ar, 'DATA_DIR', root)
    monkeypatch.setattr(ar, 'load_project', lambda _: project)
    monkeypatch.setattr('mc.human_only_gate.refuse_non_human', lambda _: None)
    monkeypatch.setattr('mc.blueprints.lead_checkin_routes.time.time', lambda: at(12).timestamp())
    store = Checkins(root, project['id'])
    store.record('later', 'lead', at(9).timestamp(), 'Later message', False, True)
    app = Flask(__name__)
    app.register_blueprint(bp)
    with app.test_client() as client:
        result = client.post('/api/project/checkins/lead-checkin/viewed',
                             json={'session_id': lead['session_id'], 'rendered_through': at(8).isoformat()})
        assert result.status_code == 204
    pending = store.pending('lead', at(13), last_send=0, channel='both', open_loops={'later'})
    assert [row['loop'] for row in pending] == ['later']
