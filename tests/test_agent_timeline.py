import json
from datetime import datetime, timezone

from flask import Flask, jsonify
import pytest

from mc import agent_timeline_authorship as authorship
from mc.agent_timeline import Timeline
from mc.agent_timeline_transcripts import TranscriptCache
from mc.blueprints import agent_routes, agent_timeline_routes
from mc.midturn_rollover import ROLL_MESSAGE
from mc.behavior_tail import _TAIL_COMPACT


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def native(number):
    return f'00000000-0000-0000-0000-{number:012d}'


def record(key, at, role, text, stop=None):
    return dict(type=role, timestamp=stamp(at), uuid=key, message=dict(
        role=role, id=key, stop_reason=stop, content=[dict(type='text', text=text)]))


def write(path, rows):
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')


def test_projection_membership_history_and_paging(tmp_path, monkeypatch):
    character = dict(name='elm', scope='global', agent_name='Elm')
    roots = [
        ('main', '', None, 'manual'), ('child', 'main', 'split-send', 'manual'),
        ('grandchild', 'child', 'split-send', 'manual'), ('left', 'grandchild', 'split-send', 'manual'),
        ('right', 'grandchild', 'split-send', 'manual'), ('schedule', '', None, 'schedule'),
        ('private', '', None, 'manual'), ('smoke', '', 'smoke', 'manual'),
        ('delegation', 'main', 'agent', 'dispatch'), ('other-agent', '', None, 'manual'),
    ]
    rows = []
    paths = {}
    for index, (sid, parent, source, trigger) in enumerate(roots, 1):
        transcript = native(index)
        paths[transcript] = tmp_path / (transcript + '.jsonl')
        rows.append(dict(session_id=sid, claude_session_id=transcript, source=source,
                         dispatched_by_session_id=parent, trigger_type=trigger, character=character,
                         task=f'Opening {sid}', ts=stamp(10 * index + 5)))
        write(paths[transcript], [
            record(f'{sid}-ask', index * 10, 'user', f'Opening {sid}'),
            record(f'{sid}-answer', index * 10 + 1, 'assistant', f'Answer {sid}', 'end_turn'),
        ])
    rows[-1]['character'] = dict(name='oak')
    rollover = native(100)
    paths[rollover] = tmp_path / (rollover + '.jsonl')
    rows[0]['claude_session_ids'] = [native(1), rollover]
    rows[0]['claude_session_id'] = rollover
    handoff = ('=== Prior conversation, started on claude, handed off here ===\nold contents\n'
               '=== End of prior conversation. Continue from here, using the above as real context. ===\n')
    state = (
        '=== Mid-task rollover state ===\n'
        '--- Message this turn was answering when the roll happened (NOT answered yet; finish it) ---\n'
        'Opening main\n\n'
        '--- Unanswered user messages (answer these first) ---\n'
        '- [00:01:49Z] Queued across rollover\n\n'
        '--- Latest user message (current direction) ---\n'
        '=== End of mid-task rollover state ===\n' + ROLL_MESSAGE
    )
    write(paths[rollover], [
        record('replay', 110, 'user', handoff + 'Opening main'),
        record('progress', 111, 'assistant', 'Working on it', 'tool_use'),
        record('unknown', 112, 'user', '[Now 2026-12-29 23:00 PST]\n\nPrior sender unknown'),
        record('answer', 113, 'assistant', 'New final reply', 'end_turn'),
        record('callback', 114, 'user', '[dispatched agent finished] callback text'),
        record('callback-final', 115, 'assistant', 'Final after callback', 'end_turn'),
        dict(type='custom-title', customTitle='Handwritten title'),
    ])
    owner = Timeline()
    monkeypatch.setattr(owner, 'source', lambda p, v, n: owner.transcripts.read(paths[n], v))
    args = dict(project_path=str(tmp_path), agent='global:elm', rows=rows, live=[],
                records=[dict(child='left', parent='grandchild', phase='moved'),
                         dict(child='ghost', parent='grandchild', phase='picked_up')],
                registry={native(7): 'marked'}, confirmed=set(), sends={})
    first = owner.page(**args, limit=3)
    assert {t['id'] for t in first['topics']} == {'main', 'child', 'grandchild', 'left', 'right'}
    assert first['items'][0]['text'] == 'Final after callback'
    more = owner.page(**args, before=tuple(first['next_cursor']))
    items = first['items'] + more['items']
    assert len({i['id'] for i in items}) == len(items)
    assert [i['text'] for i in items].count('Opening main') == 1
    assert not any(i['text'] in {'Working on it', '[dispatched agent finished] callback text'} for i in items)
    assert next(i for i in items if i['id'] == 'unknown')['who'] == 'unknown'
    assert first['items'][0]['topic_title'] == 'Handwritten title'
    write(paths[rollover], [record('roll', 110, 'user', state), record('rolled-final', 113, 'assistant', 'Final', 'end_turn')])
    recovered = owner.page(**args, topic_id='main')['items']
    assert [i['text'] for i in recovered].count('Opening main') == 1
    assert next(i for i in recovered if i['text'] == 'Queued across rollover')['time'] == 109

    args['confirmed'] = {'schedule'}
    store = authorship.Authorship(tmp_path / 'projects', 'fixture')
    store.record('schedule', 'I am here', 'human', 120)
    store.record('schedule', 'Agent follow-up', 'agent', 122)
    with paths[native(6)].open('ab') as fh:
        for item in (record('joined', 120, 'user', 'I am here'),
                     record('bot-followup', 122, 'user', 'Agent follow-up')):
            fh.write((json.dumps(item) + '\n').encode())
    args['sends'] = store.snapshot()
    schedule = owner.page(**args, topic_id='schedule')['items']
    assert [(i['who'], i['text']) for i in schedule] == [
        ('human', 'I am here'), ('agent', 'Answer schedule')]
    assert schedule[0]['timeline_send_at'] == 120
    args['registry'] = {'main': 'forgotten'}
    assert not owner.page(**args, topic_id='main')['items']


def test_an_automatic_run_is_shown_only_when_asked_for(tmp_path, monkeypatch):
    character = dict(name='elm', scope='global', agent_name='Elm')
    rows, paths = [], {}
    for index, (sid, source, trigger) in enumerate([
            ('main', None, 'manual'), ('run', 'agent', 'dispatch'), ('private', 'agent', 'dispatch'),
            ('theirs', 'agent', 'dispatch')], 1):
        paths[native(index)] = tmp_path / f'{sid}.jsonl'
        rows.append(dict(session_id=sid, claude_session_id=native(index), source=source, trigger_type=trigger,
                         character=character if sid != 'theirs' else dict(name='oak'), task=f'Opening {sid}',
                         ts=stamp(10 * index + 5)))
        write(paths[native(index)], [record(f'{sid}-ask', index * 10, 'user', f'Opening {sid}'),
                                     record(f'{sid}-answer', index * 10 + 1, 'assistant', f'Answer {sid}', 'end_turn')])
    owner = Timeline()
    monkeypatch.setattr(owner, 'source', lambda p, v, n: owner.transcripts.read(paths[n], v))
    args = dict(project_path=str(tmp_path), agent='global:elm', rows=rows, live=[], records=[],
                registry={native(3): 'marked'}, confirmed=set(), sends={}, main_id='main')
    assert [t['id'] for t in owner.page(**args)['topics']] == ['main']
    for name in ('run', native(2)):
        page = owner.page(**args, run=name)
        assert {t['id']: t['run'] for t in page['topics']} == {'main': False, 'run': True}
        assert not page['threads'], 'an automatic run gets no card in Main'
    items = owner.page(**args, run='run', topic_id='run')['items']
    assert [(i['who'], i['text']) for i in items] == [('agent', 'Answer run'), ('task', 'Opening run')]
    args['rows'][1]['task'] = 'From Dave (some_project session 4ad1d0337775), 2026-12-30. BUILD the list'
    page = owner.page(**args, run='run')
    assert next(t['title'] for t in page['topics'] if t['run']) == 'BUILD the list'
    for name in ('private', native(3), 'theirs', native(4)):
        assert [t['id'] for t in owner.page(**args, run=name)['topics']] == ['main']
    joined = owner.page(**{**args, 'confirmed': {'run'}}, run='run')
    assert {t['id']: t['run'] for t in joined['topics']} == {'main': False, 'run': False}


def test_a_message_sent_to_a_working_chat_is_shown(tmp_path):
    def queued(key, at, prompt, mode='prompt', **extra):
        return dict(type='attachment', uuid=key, timestamp=stamp(at), attachment=dict(
            type='queued_command', prompt=prompt, commandMode=mode, **extra))

    path = tmp_path / 'chat.jsonl'
    write(path, [
        record('ask', 10, 'user', 'Start the build'),
        record('step', 11, 'assistant', 'Looking at the files.', 'tool_use'),
        queued('steer', 12, '[Now 2026-01-01 09:00 PST]\n\nUse the second option'),
        queued('blocks', 13, [dict(type='text', text='And keep it short')]),
        queued('task', 14, 'Background task ended', 'task-notification'),
        queued('peer', 15, 'Internal message', isMeta=True),
        queued('child', 16, '[dispatched agent finished] Builder ended'),
        record('answer', 17, 'assistant', 'Built with option two.', 'end_turn'),
    ])
    turns = TranscriptCache().read(path, 'claude').visible(True)
    assert [(turn.role, turn.text) for turn in turns] == [
        ('prompt', 'Start the build'), ('prompt', 'Use the second option'),
        ('prompt', 'And keep it short'), ('agent', 'Built with option two.')]


def test_a_rollover_does_not_repeat_the_answered_message(tmp_path, monkeypatch):
    paths = {native(n): tmp_path / f'{n}.jsonl' for n in (1, 2)}
    write(paths[native(1)], [
        record('ask', 10, 'user', 'Start the build'),
        dict(type='attachment', uuid='steer', timestamp=stamp(20), attachment=dict(
            type='queued_command', prompt='Use the second option', commandMode='prompt')),
    ])
    write(paths[native(2)], [record('roll', 90, 'user', (
        '=== Mid-task rollover state ===\n'
        '--- Message this turn was answering when the roll happened (NOT answered yet; finish it) ---\n'
        'Start the build\n\n'
        '--- Unanswered user messages (answer these first) ---\n(none)\n\n'
        '--- Latest user message (current direction) ---\n'
        '=== End of mid-task rollover state ===\n' + ROLL_MESSAGE)),
        record('answer', 95, 'assistant', 'Built.', 'end_turn')])
    character = dict(name='elm', scope='global', agent_name='Elm')
    rows = [dict(session_id='main', claude_session_id=native(2), claude_session_ids=[native(1), native(2)],
                 trigger_type='manual', character=character, task='Start the build', ts=stamp(96))]
    view = Timeline()
    monkeypatch.setattr(view, 'source', lambda p, v, n: view.transcripts.read(paths[n], v))
    page = view.page(project_path=str(tmp_path), agent='global:elm', rows=rows, live=[], records=[],
                     registry={}, confirmed=set(), sends={}, limit=50)
    assert sorted(item['text'] for item in page['items']) == ['Built.', 'Start the build', 'Use the second option']


def test_messages_shown_before_the_transcript_exists_are_marked(tmp_path, monkeypatch):
    path = tmp_path / '1.jsonl'
    character = dict(name='elm', scope='global', agent_name='Elm')
    rows = [dict(session_id='fresh', claude_session_id=native(1), trigger_type='manual', character=character,
                 task='Check the build', started_at=stamp(10), ts=stamp(10))]
    view = Timeline()
    monkeypatch.setattr(view, 'source', lambda p, v, n: view.transcripts.read(path, v) if path.exists() else None)

    def items():
        return view.page(project_path=str(tmp_path), agent='global:elm', rows=rows, live=[], records=[],
                         registry={}, confirmed=set(), sends={}, topic_id='fresh')['items']

    before = items()
    write(path, [record('ask', 13, 'user', 'Check the build')])
    after = items()
    assert [item['text'] for item in before] == [item['text'] for item in after] == ['Check the build']
    assert before[0]['id'] != after[0]['id']
    assert before[0]['stand_in'] is True and 'stand_in' not in after[0]


def test_a_working_chat_names_its_current_step_without_the_command(tmp_path, monkeypatch):
    path = tmp_path / '1.jsonl'
    character = dict(name='elm', scope='global', agent_name='Elm')
    row = dict(session_id='busy', claude_session_id=native(1), trigger_type='manual', character=character,
               task='Check the build', started_at=stamp(10), ts=stamp(10), status='running')
    view = Timeline()
    monkeypatch.setattr(view, 'source', lambda p, v, n: view.transcripts.read(path, v))

    def tool(key, at, name, **given):
        return dict(type='assistant', timestamp=stamp(at), uuid=key, message=dict(
            role='assistant', id=key, stop_reason='tool_use',
            content=[dict(type='tool_use', name=name, input=given)]))

    def step(*rows):
        write(path, rows)
        return view.page(project_path=str(tmp_path), agent='global:elm', rows=[row], live=[], records=[],
                         registry={}, confirmed=set(), sends={}, topic_id='busy')['topics'][0]['step']

    ask = record('ask', 10, 'user', 'Check the build')
    bash = tool('a', 11, 'Bash', command='deploy --token hunter2', description='Read the build log')
    read = tool('b', 12, 'Read', file_path='C:\\work\\build.log')
    assert step(ask) == ''
    assert step(ask, bash) == 'Read the build log'
    assert step(ask, bash, read) == 'Reading build.log'
    assert step(ask, bash, read, tool('c', 13, 'Bash', command='deploy --token hunter2')) == 'Running a command'
    assert step(ask, bash, read, record('next', 14, 'user', 'And the tests?')) == ''
    row['status'] = 'completed'
    assert step(ask, bash) == ''


def test_a_working_chat_carries_its_latest_progress_message(tmp_path, monkeypatch):
    path = tmp_path / '1.jsonl'
    character = dict(name='elm', scope='global', agent_name='Elm')
    row = dict(session_id='busy', claude_session_id=native(1), trigger_type='manual', character=character,
               task='Check the build', started_at=stamp(10), ts=stamp(10), status='running')
    view = Timeline()
    monkeypatch.setattr(view, 'source', lambda p, v, n: view.transcripts.read(path, v))

    def block(message, key, at, content, reason):
        return dict(type='assistant', timestamp=stamp(at), uuid=key,
                    message=dict(role='assistant', id=message, stop_reason=reason, content=[content]))

    def page(*rows):
        write(path, rows)
        got = view.page(project_path=str(tmp_path), agent='global:elm', rows=[row], live=[], records=[],
                        registry={}, confirmed=set(), sends={}, topic_id='busy')
        return got['topics'][0]['note'], [item['text'] for item in got['items'] if item['who'] == 'agent']

    ask = record('ask', 10, 'user', 'Check the build')
    call = dict(type='tool_use', name='Read', input={})
    # One message is written as a row per block, the text before its tool call.
    first = [block('m1', 'a', 11, dict(type='text', text='Reading the log.'), None), block('m1', 'b', 12, call, 'tool_use')]
    second = record('c', 13, 'assistant', 'Found the failing step.', 'tool_use')
    assert page(ask) == ('', [])
    assert page(ask, *first) == ('Reading the log.', [])
    assert page(ask, *first, second) == ('Found the failing step.', [])
    assert page(ask, *first, second, block('m3', 'd', 14, call, 'tool_use')) == ('Found the failing step.', [])
    assert page(ask, *first, record('e', 15, 'assistant', 'Fixed.', 'end_turn')) == ('', ['Fixed.'])
    assert page(ask, *first, record('next', 16, 'user', 'And the tests?')) == ('', [])
    row['status'] = 'completed'
    assert page(ask, *first) == ('', [])


def test_uncertain_newline_and_codex_commentary(tmp_path):
    path = tmp_path / 'rollout.jsonl'
    def codex(at, role, text, phase=None):
        return dict(type='response_item', timestamp=stamp(at), payload=dict(type='message', role=role,
                    phase=phase, content=[dict(type='input_text' if role == 'user' else 'output_text', text=text)]))

    write(path, [codex(10, 'user', 'Prompt'), codex(11, 'assistant', 'Narration', 'commentary')])
    cache = TranscriptCache()
    assert [t.text for t in cache.read(path, 'codex').visible(False)] == ['Prompt']
    assert cache.read(path, 'codex').note == 'Narration'
    data = json.dumps(codex(12, 'assistant', 'Answer', 'final_answer')).encode()
    with path.open('ab') as fh:
        fh.write(data[:30])
    assert len(cache.read(path, 'codex').visible(False)) == 1
    with path.open('ab') as fh:
        fh.write(data[30:] + b'\n')
    assert [t.text for t in cache.read(path, 'codex').visible(False)] == ['Prompt', 'Answer']


@pytest.mark.parametrize('notice', [
    '[build_check.py, started by you] completed successfully.',
    '[The dashboard operator converted this to a regular chat. '
    'Treat scheduled instructions below as prior conversation.]',
    '[dispatched agent finished] callback text',
])
def test_notices_hide_only_the_prompt_and_leave_the_final_reply(tmp_path, notice):
    path = tmp_path / 'fixture.jsonl'
    write(path, [
        record('ask', 1, 'user', _TAIL_COMPACT + '\nOpening request'),
        record('answer', 2, 'assistant', 'Answer to request', 'end_turn'),
        record('notice', 3, 'user', _TAIL_COMPACT + '\n\n' + notice),
        record('notice-answer', 4, 'assistant', 'Final reply after the notice', 'end_turn'),
    ])
    owner = Timeline()
    transcript = owner.transcripts.read(path, 'claude')
    owner.source = lambda *args: transcript
    result = owner.page(project_path=str(tmp_path), agent='global:elm', live=[], records=[], registry={},
                        confirmed=set(), sends={}, rows=[dict(session_id='fixture', claude_session_id=native(1),
                            task=_TAIL_COMPACT + '\nOpening request', character=dict(name='elm', scope='global'))])
    assert result['topics'][0]['title'] == 'Opening request'
    assert [(i['who'], i['text']) for i in result['items']] == [
        ('agent', 'Final reply after the notice'), ('agent', 'Answer to request'), ('human', 'Opening request'),
    ]


def test_http_privacy_and_unknown_target(tmp_path, monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(agent_timeline_routes.bp)
    app.register_blueprint(agent_routes.bp)
    projects = tmp_path / 'projects'
    monkeypatch.setattr(agent_routes, 'DATA_DIR', projects)
    monkeypatch.setattr(agent_routes, 'load_project', lambda pid: {'project_path': str(tmp_path)})
    monkeypatch.setattr(agent_routes, '_load_agent_log', lambda *a, **k: [])
    monkeypatch.setattr(agent_routes, '_mark_human_joined', lambda *a: None)
    monkeypatch.setattr(agent_routes, '_observe_habit_cue', lambda *a: None)
    monkeypatch.setattr(agent_routes, '_find_transcript_file', lambda *a: None)
    monkeypatch.setattr(agent_routes._off_record, 'snapshot', lambda: {})
    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal',
                        lambda *a, **kw: (_ for _ in ()).throw(AssertionError('unexpected dispatch')))
    client = app.test_client()
    url = '/api/project/timeline-fixture/agent-timeline?agent=global:elm'
    assert client.get(url).json == dict(main_id='', items=[], topics=[], threads=[], next_cursor=None)
    assert client.get(url + '&before=[]').status_code == 400
    monkeypatch.setattr(agent_routes._off_record, 'snapshot', lambda: None)
    assert client.get(url).status_code == 503
    result = client.post('/api/project/timeline-fixture/agent/send',
                         json=dict(session_id='missing', message='Keep this', require_existing=True))
    assert result.status_code == 409
    assert not result.json['ok']


def test_authorship_records_only_acknowledged_server_attribution(tmp_path, monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(agent_routes, 'agent_sessions', {'sample': dict(project_id='fixture', session_id='sample')})
    monkeypatch.setattr(authorship.off_record, 'snapshot', lambda: {})
    calls = iter([('manual', ''), ('dispatch', 'agent')])
    monkeypatch.setattr(authorship.caller_attribution, 'resolve_send', lambda *a: next(calls))

    @app.post('/<project_id>')
    @authorship.track_accepted('message')
    def send(project_id):
        from flask import request
        return jsonify(ok=request.json['message'] != 'Refused', session_id='sample')

    client = app.test_client()
    human, agent, refused = [client.post('/fixture', json={'message': message, 'who': 'human'},
                            headers={'Origin': 'http://fixture.test'}).json
                            for message in ['Human reply', 'Agent reply', 'Refused']]
    recorded = authorship.Authorship(tmp_path / 'projects', 'fixture').snapshot()['sample']
    assert human['timeline_send_at'] == recorded[authorship.fingerprint('Human reply')][0][1]
    assert 'timeline_send_at' not in agent and 'timeline_send_at' not in refused
    assert {key: values[0][0] for key, values in recorded.items()} == {
        authorship.fingerprint('Human reply'): 'human', authorship.fingerprint('Agent reply'): 'agent'}


def test_a_human_send_pays_for_one_attribution(tmp_path, monkeypatch):
    app = Flask(__name__)
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(agent_routes, 'agent_sessions', {'sample': dict(project_id='fixture', session_id='sample')})
    monkeypatch.setattr(authorship.off_record, 'snapshot', lambda: {})
    scans = []
    monkeypatch.setattr(authorship.caller_attribution, 'resolve_send', lambda *a: scans.append(1) or ('manual', ''))

    @app.post('/<project_id>')
    @authorship.track_accepted('message')
    @agent_routes._track_ledger_human_send
    def send(project_id):
        return jsonify(ok=True, session_id='sample')

    reply = app.test_client().post('/fixture', json={'message': 'Hello'}, headers={'Origin': 'http://fixture.test'})
    assert reply.json['timeline_send_at']
    assert scans == [1]
    app.test_client().post('/fixture', json={'message': 'From a script'})
    assert scans == [1]
    sends = authorship.Authorship(tmp_path / 'projects', 'fixture').snapshot()['sample']
    assert sends[authorship.fingerprint('Hello')][0][0] == 'human'
    assert sends[authorship.fingerprint('From a script')][0][0] == 'agent'
