"""The Main feed, saved lead selection, and recorded rollover joins."""
import json

from flask import Flask, jsonify

from mc import lead_conversation, thread_entry
from mc.agent_timeline import Timeline
from mc.blueprints import agent_routes, agent_timeline_routes
from mc.thread_feed import FeedPages


def test_a_moved_card_stays_on_its_original_page_until_reload():
    def card(sid, at):
        return dict(id=f'thread:{sid}', session=sid, time=at)

    feed = FeedPages()
    scope = ('fixture', 'global:elm', 'main')
    cards = [card('newest', 30), card('middle', 20), card('oldest', 10)]
    first, cursor = feed.page(scope, [], cards, 1, None)
    changed = [card('newest', 50), card('middle', 40), card('oldest', 10)]
    middle, cursor = feed.page(scope, [], changed, 1, tuple(cursor))
    last, cursor = feed.page(scope, [], changed, 1, tuple(cursor))
    assert [r['session'] for r in first + middle + last] == ['newest', 'middle', 'oldest']
    assert middle[0]['time'] == 40 and cursor is None
    assert [r['session'] for r in feed.page(scope, [], [*changed[:2], card('oldest', 60)], 1, None)[0]] == ['oldest']


def test_rollover_rows_join_only_with_recorded_predecessors(tmp_path, monkeypatch):
    first = '00000000-0000-0000-0000-000000000001'
    second = '00000000-0000-0000-0000-000000000002'
    separate = '00000000-0000-0000-0000-000000000003'
    handoff = (f'=== Prior conversation, started on claude (session {first}), handed off here ===\n'
               'User: Shared subject\n'
               '=== End of prior conversation. Continue from here, using the above as real context. ===\n')
    for sid, body, day in [(first, 'Shared subject', '01'), (second, handoff + 'Follow-up', '02'),
                           (separate, 'Shared subject', '03')]:
        row = dict(type='user', uuid=sid, timestamp=f'2026-12-{day}T00:00:00Z', message={'content': body})
        (tmp_path / sid).write_text(json.dumps(row) + '\n', encoding='utf-8')
    char = {'scope': 'global', 'name': 'elm'}
    rows = [dict(claude_session_id=sid, task='Shared subject', character=char, ts=f'2026-12-{day}',
                 session_id='main' if sid == second else '', synthesized=sid != second)
            for sid, day in [(first, '01'), (second, '02'), (separate, '03')]]
    timeline = Timeline()
    monkeypatch.setattr(timeline, 'source', lambda p, v, n: timeline.transcripts.read(tmp_path / n, v))
    args = dict(project_path=str(tmp_path), project_id='fixture', agent='global:elm', rows=rows,
                live=[], records=[], registry={}, confirmed=set(), sends={}, main_id='main')
    data = timeline.page(**args)
    assert {t['id'] for t in data['topics']} == {'main', separate}
    assert [r['text'] for r in data['items'] if r['topic_id'] == 'main'] == ['Follow-up', 'Shared subject']
    assert data['threads'][0]['topic_id'] == separate
    assert timeline.page(**{**args, 'registry': {first: 'forgotten'}})['main_id'] == ''
    rows[1]['trigger_type'] = 'schedule'
    assert {t['id'] for t in timeline.page(**{**args, 'main_id': ''})['topics']} == {separate}
    assert {t['id'] for t in timeline.page(**{**args, 'main_id': '', 'confirmed': {'main'}})['topics']} == {'main', separate}


def test_opening_a_thread_bypasses_main_and_reading_never_creates_a_link(tmp_path, monkeypatch):
    project = dict(id='fixture', project_path=str(tmp_path), default_character='global:elm')
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(agent_routes, 'load_project', lambda pid: project)
    monkeypatch.setattr(agent_routes, '_load_agent_log', lambda *a, **k: [])
    sessions = {}
    monkeypatch.setattr(agent_routes, 'agent_sessions', sessions)
    monkeypatch.setattr(lead_conversation.off_record, 'snapshot', lambda: {})
    monkeypatch.setattr(agent_routes._caller_attribution, 'resolve_dispatch', lambda *a: ('manual', 'ui'))
    monkeypatch.setattr(agent_routes._dispatch_lineage, 'lineage_caller_session', lambda *a: '')
    monkeypatch.setattr(agent_routes._pace_route, 'attach', lambda *a, **k: None)

    def dispatch(pid, task, resume, *, reuse_session_id, trigger_id, **kw):
        assert not resume
        sid = reuse_session_id or 'fresh-thread'
        sessions[sid] = dict(session_id=sid, task=task, project_id=pid, trigger_id=trigger_id,
                             status='running', character={'scope': 'global', 'name': 'elm'})
        return sid

    sends = []
    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal', dispatch)
    monkeypatch.setattr(agent_routes, 'agent_send', lambda pid: sends.append(pid) or jsonify(ok=True))
    app = Flask(__name__)
    app.register_blueprint(agent_routes.bp)
    app.register_blueprint(agent_timeline_routes.bp)
    client = app.test_client()
    url = '/api/project/fixture/agent-timeline?agent=global:elm'
    link = lead_conversation.link_path(agent_routes.DATA_DIR, 'fixture')
    assert client.get(url).json['main_id'] == '' and not link.exists()

    def post(mode, main_id=''):
        return client.post('/api/project/fixture/agent/dispatch', json={
            'task': 'Hello', 'character': 'global:elm', 'source': 'ui',
            'conversation': mode, 'main_id': main_id,
        })

    assert post('thread').json['session_id'] == 'fresh-thread'
    assert client.get(url).json['main_id'] == '' and not link.exists()
    main = post('main').json['session_id']
    assert client.get(url).json['main_id'] == main and link.exists()
    assert post('thread').json['session_id'] != main
    assert post('main').status_code == 409 and not sends
    assert post('main', main).json['ok'] and sends == ['fixture']


def test_agent_selection_keeps_the_project_lead_link(tmp_path, monkeypatch):
    p = {'id': 'fixture', 'default_character': 'global:elm'}
    link = lead_conversation.link_path(tmp_path / 'projects', p['id'])
    monkeypatch.setattr(lead_conversation.off_record, 'snapshot', lambda: {})
    rows = [dict(session_id=sid, character=dict(scope='global', name=name), status='running')
            for sid, name in [('lead', 'elm'), ('staff', 'oak')]]
    assert lead_conversation.select(link, p, rows, agent='global:oak')[1] == rows[1]
    assert not link.exists()
    lead_conversation.save_link(link, p, 'staff', agent='global:oak')
    lead_conversation.save_link(link, p, 'lead')
    assert lead_conversation.select(link, p, rows) == ('lead', rows[0])
    assert lead_conversation.select(link, p, rows, agent='global:oak') == ('staff', rows[1])
