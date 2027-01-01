"""Regression tests for the warm Claude Code transcript freshness check."""

import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from mc import agent_runtime, native_chat_freshness as freshness
from test_context_rollover_live_followup import env, _session, _wait  # noqa: F401


def _row(kind, uuid, content, *, message_id='', **fields):
    return {'type': kind, 'uuid': uuid, 'message': {'role': kind, 'content': content,
                                                  'id': message_id}, **fields}


def _assistant(uuid='our-reply', **fields):
    return _row('assistant', uuid, [{'type': 'text', 'text': 'reply'}], **fields)


def _append(path, *rows):
    with path.open('a', encoding='utf-8') as file:
        for row in rows:
            file.write(json.dumps(row) + '\n')


@pytest.mark.parametrize('outside', [
    _row('user', 'outside-prompt', 'prompt from Claude Code'),
    _assistant('outside-reply', message_id='another-api-message'),
])
def test_outside_turn_after_owned_reply(tmp_path, outside):
    path = tmp_path / 'chat.jsonl'
    _append(path, _row('user', 'our-prompt', 'our own prompt'),
            _assistant(message_id='our-api-message'), outside, {'type': 'custom-title'})
    assert freshness.has_outside_turn(path, 'our-reply', 'our-api-message')


def test_ours_and_late_transcript_rows_do_not_signal_staleness(tmp_path):
    path = tmp_path / 'chat.jsonl'
    _append(path, _row('user', 'our-prompt', 'our own prompt'),
            _assistant('earlier-reply', message_id='our-earlier-api-message'),
            _assistant(message_id='our-api-message'),
            _assistant('another-reply-block', message_id='our-api-message'),
            _assistant('subagent-reply', isSidechain=True),
            _assistant('subagent-stream-reply', parent_tool_use_id='agent-tool'),
            _assistant('synthetic-reply', madeBy='harness'),
            _row('user', 'tool-result', [{'type': 'tool_result', 'content': 'done'}]),
            _row('user', 'hook', 'hook feedback', rowSource='hook'),
            _row('user', 'injected', 'system input', promptSource='system'),
            _row('user', 'compact', 'compaction summary', isCompactSummary=True),
            {'type': 'system', 'subtype': 'compact_boundary'},
            {'type': 'summary'}, {'type': 'custom-title'}, {'type': 'queue-operation'})
    assert not freshness.has_outside_turn(path, 'our-reply', 'our-api-message')


def test_own_prompt_without_an_assistant_reply_does_not_signal_staleness(tmp_path, monkeypatch):
    path = tmp_path / 'chat.jsonl'
    session = {'session_id': 'native-chat', 'claude_session_id': 'vendor', 'mode': 'B',
               'process_alive': True, 'status': 'idle', 'proc': SimpleNamespace(pid=111)}
    freshness.note_assistant(session, session['proc'], _assistant(session_id='vendor'))
    own = json.loads(freshness.user_packet(session, 'own follow-up'))
    _append(path, _assistant(), own)
    monkeypatch.setattr(agent_runtime.get_runtime('claude'), 'transcript_path', lambda *args: path)
    assert not freshness.is_stale(session, str(tmp_path))
    _append(path, _row('user', 'another-process', 'the same text could be sent outside'))
    assert freshness.is_stale(session, str(tmp_path))


def test_tail_read_is_bounded_and_finds_rows_across_chunks(tmp_path, monkeypatch):
    path = tmp_path / 'chat.jsonl'
    path.write_bytes(b'ignored prefix\n' * 10000)
    _append(path, _assistant(), {'type': 'summary', 'summary': 'x' * 500},
            _row('user', 'outside-prompt', [{'type': 'image'}]))
    monkeypatch.setattr(freshness, '_TAIL_LIMIT', 1024)
    monkeypatch.setattr(freshness, '_CHUNK_SIZE', 64)
    assert freshness.has_outside_turn(path, 'our-reply', '')
    _append(path, {'type': 'summary', 'summary': 'x' * 2000})
    with pytest.raises(ValueError, match='absent from transcript tail'):
        freshness.has_outside_turn(path, 'our-reply', '')


@pytest.mark.parametrize('problem', ['missing', 'unreadable', 'unrecognised'])
def test_transcript_failure_uses_the_normal_send(env, monkeypatch, problem):
    path = env['pp'] / 'chat.jsonl'
    session = _session('native-chat')
    env['sessions']['native-chat'] = session
    proc = session['proc']
    freshness.note_assistant(session, proc,
                             _assistant(session_id=session['claude_session_id']))
    runtime = agent_runtime.get_runtime('claude')
    monkeypatch.setattr(runtime, 'transcript_path', lambda *args: path if problem != 'missing' else None)
    if problem == 'unreadable':
        open_path = Path.open

        def open_file(self, *args, **kwargs):
            if self == path:
                raise PermissionError('unreadable transcript')
            return open_path(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'open', open_file)
    elif problem == 'unrecognised':
        _append(path, _assistant(), {'type': 'user', 'version': 'future'})
    logged = []
    monkeypatch.setattr(freshness, '_log', logged.append)
    response = env['client'].post('/api/project/p1/agent/followup', json={
        'session_id': 'native-chat', 'message': 'deliver this once',
    })
    assert response.status_code == 200, response.get_json()
    assert _wait(lambda: proc.stdin.written)
    assert len(proc.stdin.written) == 1
    assert json.loads(proc.stdin.written[0])['message']['content'].endswith('deliver this once')
    assert session['proc'] is proc
    assert any('native-chat-freshness' in line for line in logged)


def test_deferred_refresh_settles_the_actual_delivery_after_publication():
    from mc.pending_delivery import publication_boundary

    session = {'log_lines': []}
    freshness.begin_refresh(session)
    environ = {'clayrune.defer_delivery_ack': True}

    def respawn():
        assert session[freshness.REFRESHING]
        return {'ack': 'written'}

    with publication_boundary():
        response = freshness.dispatch_refresh(session, respawn, None, environ, durable=True)
        assert response == {'stdin_write_ack': 'pending'}
        assert environ['clayrune.pending_delivery_ack']['ack'] == 'pending'
    assert environ['clayrune.pending_delivery_ack']['ack'] == 'written'
    assert freshness.REFRESHING not in session


def test_stale_warm_followup_resumes_same_chat_and_acks_fresh_stdin(env, monkeypatch):
    ar = env['ar']
    session = _session('native-chat')
    session.update(character={'name': 'sample', 'scope': 'global'}, incognito=True,
                   pinned_model='haiku', _agent_cwd=str(env['pp']))
    env['sessions']['native-chat'] = session
    old_proc = session['proc']
    old_proc.wait = lambda timeout: 0
    replacement = _session('stand-in')['proc']
    trace = []

    def close(proc, *, context):
        assert proc is old_proc
        trace.append('old EOF')
        proc.alive = False

    def spawn(command, **kwargs):
        assert trace == ['old EOF'] and old_proc.poll() == 0
        assert kwargs['cwd'] == str(env['pp'])
        assert command[1:3] == ['-r', session['claude_session_id']]
        assert command[3:5] == ['--model', 'haiku']
        assert command[-1] == 'fresh persona context'
        trace.append('spawned')
        return replacement

    def context(project, live, message):
        assert live is session and live['incognito'] and live['character']['name'] == 'sample'
        return 'fresh persona context'

    monkeypatch.setattr(freshness, 'is_stale', lambda *args: True)
    monkeypatch.setattr(ar, '_bounded_stdin_close', close)
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)
    monkeypatch.setattr(ar, '_fresh_context_for', context)
    monkeypatch.setattr(ar, '_sysprompt_file_args', lambda text: (['--append-system-prompt', text], None))
    monkeypatch.setattr(ar, '_build_claude_flags', lambda *args, **kwargs: ['--model', kwargs['model_override']])
    response = env['client'].post('/api/project/p1/agent/followup', json={
        'session_id': 'native-chat', 'message': 'deliver on the replacement', '_durable_delivery_ack': True,
    })
    assert response.get_json() == {'ok': True, 'resumed': True, 'session_id': 'native-chat',
                                   'stdin_write_ack': 'written'}
    assert trace == ['old EOF', 'spawned'] and not old_proc.stdin.written
    assert len(replacement.stdin.written) == 1
    assert json.loads(replacement.stdin.written[0])['message']['content'].endswith('deliver on the replacement')


@pytest.mark.parametrize('role_schedule', [False, True])
def test_scheduled_refresh_retires_the_warm_process_before_revival(env, monkeypatch, role_schedule):
    from dataclasses import asdict
    from mc.blueprints import scheduler_routes
    from mc import steward_role_dispatch as role

    ar = env['ar']
    project = env['project']
    session = _session('scheduled-chat')
    env['sessions']['scheduled-chat'] = session
    proc = session['proc']
    manager = SimpleNamespace(lock=threading.RLock(), ensure_guardian=lambda: None)
    trace = []
    prepared = role.Prepared({'name': 'owner'}, asdict(role.Selection('global:owner', 'claude', 'haiku', '')), 'rules')

    def close(old, *, context):
        assert old is proc and context == 'native-chat-refresh'
        old.alive = False
        trace.append('old EOF')

    def revive(pid, sid, task, p, **kwargs):
        assert (pid, sid, task, p) == ('p1', 'scheduled-chat', 'scheduled delivery', project)
        assert kwargs['native_refresh'] is session and session[freshness.REFRESHING]
        assert trace == ['old EOF'] and not proc.stdin.written and not session['process_alive']
        assert kwargs == ({'native_refresh': session, 'role_context': prepared} if role_schedule
                          else {'native_refresh': session, 'scheduled': True})
        trace.append('revived')
        return True

    proc.wait = lambda timeout: 0
    monkeypatch.setattr(freshness, 'is_stale', lambda *args: True)
    monkeypatch.setattr(ar, '_bounded_stdin_close', close)
    monkeypatch.setattr(scheduler_routes, 'get_manager', lambda pid: manager)
    monkeypatch.setattr(scheduler_routes, '_pid_is_alive', lambda pid: True)
    monkeypatch.setattr(scheduler_routes, '_revive_from_agent_log', revive)
    if role_schedule:
        services = role.SchedulerServices(scheduler_routes, lambda *args: '')
        assert services.deliver(project, {'id': 'schedule'}, 'scheduled delivery', prepared,
                                {'session_id': 'scheduled-chat'}) == ('scheduled-chat', 'revived')
    else:
        assert scheduler_routes._scheduled_continue(project, 'p1', 'scheduled-chat',
                                                    'scheduled delivery') == 'revived'
    assert trace == ['old EOF', 'revived'] and freshness.REFRESHING not in session


def test_anchor_from_a_replaced_process_is_not_reused(tmp_path, monkeypatch):
    session = {'session_id': 'native-chat', 'claude_session_id': 'vendor', 'mode': 'B',
               'process_alive': True, 'status': 'idle', 'proc': SimpleNamespace(pid=111)}
    freshness.note_assistant(session, session['proc'], _assistant(session_id='vendor'))
    session['proc'] = SimpleNamespace(pid=222)
    runtime = agent_runtime.get_runtime('claude')

    def lookup(*args):
        pytest.fail('should not look up the previous process transcript anchor')

    monkeypatch.setattr(runtime, 'transcript_path', lookup)
    assert not freshness.is_stale(session, str(tmp_path))
