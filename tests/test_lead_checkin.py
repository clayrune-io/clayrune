from datetime import datetime, timedelta
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from mc import lead_checkin as checkin, lead_checkin_settings as prefs, lead_conversation, off_record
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
    monkeypatch.setattr(ar, 'get_manager', lambda _: SimpleNamespace(lock=RLock()))
    monkeypatch.setattr(ar, '_load_agent_log', lambda *a, **k: [])
    monkeypatch.setattr(ar, '_isolated_resume_kwargs', lambda *a, **k: {})
    monkeypatch.setattr(prefs, 'capability', lambda *a, **kw: prefs.Capability('claude', email_reason='held'))
    return tmp_path / 'projects', project, lead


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


def test_quiet_completion_and_reconstruction_hide_checkin_internals(checkin_project):
    root, project, lead = checkin_project
    lead[checkin.TURN] = {'history': TimestampedLines(['Prior']), 'loops': {'1': 'one'},
                          'title': lead['task'], 'channel': 'chat'}
    lead['log_lines'] = TimestampedLines(['Quiet internal work', '{}'])
    assert checkin.visible_lines(lead) == ['Prior']
    checkin.complete(lead, '{}', root, at(8))
    assert lead['log_lines'] == ['Prior']
    assert not Checkins(root, project['id']).history('lead')
    assert checkin.display_turns([
        ('user', 'Earlier question', 1), ('assistant', 'Earlier answer', 2),
        ('user', checkin.MARKER + '\n' + checkin.DIRECTIVE, 3), ('assistant', '{}', 4),
        ('user', 'Another question', 5), ('assistant', 'Another answer', 6),
    ]) == [('user', 'Earlier question', 1), ('assistant', 'Earlier answer', 2),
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
    assert 'Gemini' in prefs.capability(project).email_reason
    assert 'OpenCode' in prefs.capability(project, 'opencode').checkin_reason
    with pytest.raises(ValueError, match='Gemini chats cannot be woken'):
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
