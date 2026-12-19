"""Mid-turn context rollover (mc/midturn_rollover.py + the two Claude stream
readers in agent_routes).

The token trigger used to be evaluated only when a message ARRIVED. A
dispatched worker with one prompt and a long tool loop crossed the threshold
mid-turn and nothing looked (docs/_journal/rollover-not-firing.md). These tests
drive the REAL Mode B reader over a scripted stdout so they fail on the old
behaviour (no roll at all) and pin: one roll, at a tool boundary, carrying the
task + git state, keeping the MC session_id and spawner callback, and nothing
at all when `midturn_rollover_enabled` is off.

Never spawns a real model CLI. Three things enforce that, because a roll
starts a daemon `_do_respawn` thread that can outlive the test that caused it
(measured 2026-09-18: it launched the real claude.exe in 5 of 10 runs):
the `env` fixture joins every respawn thread before it restores anything and
fails the test if one is still alive; its fake Popen refuses (and records) any
spawn whose cwd is not THIS test's project dir, so a stray can never be counted
as this test's own spawn; and tests/conftest.py blocks real CLI binaries
outright.
"""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

CSID = '3f6c790f-9ec2-4ded-9793-970a6a2f340b'
TASK = 'Refactor the widget cache and keep the public API stable. (ORIGINAL TASK)'
_REAL_POPEN = subprocess.Popen


class _Stdin:
    def __init__(self):
        self.written = []

    def write(self, s):
        self.written.append(s)

    def flush(self):
        pass

    def close(self):
        pass


class _Proc:
    def __init__(self, stdout=(), pid=424242):
        self.pid = pid
        self.stdin = _Stdin()
        self.stdout = stdout

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def _assistant(text_or_tool, ctx, mid, parent=None):
    """One streamed assistant message whose usage totals `ctx` context tokens.
    `parent` marks a subagent (Task) message, as the CLI does."""
    block = ({'type': 'tool_use', 'id': text_or_tool, 'name': 'Bash',
              'input': {'command': f'echo {text_or_tool}', 'description': 'probe'}}
             if text_or_tool.startswith('tool') else
             {'type': 'text', 'text': text_or_tool})
    return json.dumps({'type': 'assistant', 'session_id': CSID,
                       'parent_tool_use_id': parent, 'message': {
        'id': mid, 'content': [block],
        'usage': {'input_tokens': ctx, 'cache_read_input_tokens': 0,
                  'cache_creation_input_tokens': 0, 'output_tokens': 10}}}) + '\n'


def _tool_result(tool_id, parent=None):
    return json.dumps({'type': 'user', 'parent_tool_use_id': parent,
                       'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': tool_id, 'content': 'ok'}]}}) + '\n'


def _tool_result_text(tool_id, text, parent=None):
    """Like `_tool_result` but with caller-chosen content, for MC-964 Step C's
    tool-result-head carry (the fixed 'ok' body above never exercises it)."""
    return json.dumps({'type': 'user', 'parent_tool_use_id': parent,
                       'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': tool_id, 'content': text}]}}) + '\n'


def _assistant_write(tool_id, file_path, ctx, mid, parent=None):
    """A streamed `Write` tool_use targeting `file_path` — MC-964 Step C's
    journal-path carry keys off the `file_path` input, which `_assistant`
    above never produces (it only emits Bash/text blocks)."""
    block = {'type': 'tool_use', 'id': tool_id, 'name': 'Write',
             'input': {'file_path': file_path, 'content': 'x'}}
    return json.dumps({'type': 'assistant', 'session_id': CSID,
                       'parent_tool_use_id': parent, 'message': {
        'id': mid, 'content': [block],
        'usage': {'input_tokens': ctx, 'cache_read_input_tokens': 0,
                  'cache_creation_input_tokens': 0, 'output_tokens': 10}}}) + '\n'


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def _over(tokens, source):
    """The threshold check production uses (`midturn_rollover.roll_decision`):
    the resolver every rollover path shares, asked through the decision."""
    from mc import rollover_decision
    return rollover_decision.capture(source, 'midturn', 'tokens', tokens).crosses_threshold


@pytest.fixture()
def env(tmp_path, monkeypatch, survive_restart_off):
    import server  # noqa: F401  (registers the blueprint)
    from mc import memory as mc_memory
    from mc import state as mc_state
    from mc import midturn_rollover
    from mc.blueprints import agent_routes as ar
    from mc.delegation_delivery import DeliveryStore

    monkeypatch.setattr(ar._agent_runtime, '_find_claude_transcript', lambda *_: None)
    # The roll's memory write derives <claude home>/projects/<encoded tmp path>/
    # memory from the project path; unpatched, every run leaves a dir and a
    # SESSION_LOG.md in the operator's real vendor home (MC-1179 T8-7).
    monkeypatch.setattr(mc_memory, 'CLAUDE_HOME', tmp_path / 'vendor_home' / 'projects')
    # The reader's teardown builds a Scribe one-shot, which asks the installed
    # CLI its version first. `_popen` below stubs the one-shot but not that
    # probe, so a cold version cache ran the operator's real `claude`.
    from mc import desk_peer_fence
    monkeypatch.setattr(desk_peer_fence, 'cli_version', lambda *_: None)
    project_path = tmp_path / 'proj'
    project_path.mkdir()
    for args in (['init', '-q'], ['config', 'user.email', 't@example.invalid'],
                 ['config', 'user.name', 't']):
        subprocess.run(['git', *args], cwd=project_path, check=True)
    (project_path / 'tracked.txt').write_text('a\n')
    subprocess.run(['git', 'add', 'tracked.txt'], cwd=project_path, check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'init'], cwd=project_path, check=True)
    (project_path / 'tracked.txt').write_text('a\nb\n')          # unstaged diff
    (project_path / 'new_untracked_file.py').write_text('x = 1\n')  # untracked

    project = {'id': 'p1', 'project_path': str(project_path), 'provider': 'claude'}
    real_reader = ar._read_agent_stream_b
    real_reader_a = ar._read_agent_stream
    real_fresh = ar._fresh_context_for
    monkeypatch.setattr(ar, 'load_project', lambda pid: project)
    monkeypatch.setattr(ar, '_delivery_store', DeliveryStore(tmp_path / 'delegation.db'))
    monkeypatch.setattr(ar, '_load_agent_log', lambda pid, **_kw: [])
    monkeypatch.setattr(ar._memory_turn, 'refresh_for_turn', lambda *a, **k: {'block': ''})
    monkeypatch.setattr(ar._behavior_tail, 'render', lambda *a, **k: '')
    monkeypatch.setitem(mc_state.CONFIG, 'sticky_agent_settings', False)
    monkeypatch.setitem(mc_state.CONFIG, 'auto_model_enabled', False)
    monkeypatch.setitem(mc_state.CONFIG, 'context_rollover_tokens', 200_000)
    monkeypatch.setitem(mc_state.CONFIG, 'midturn_rollover_enabled', True)
    monkeypatch.setattr(ar, '_session_too_large', lambda pp, sid: (False, 4096))
    events = []
    monkeypatch.setattr(ar, '_kill_proc_background', lambda *a, **k: events.append('kill'))
    monkeypatch.setattr(ar, '_unregister_process', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_register_process', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_hide_windows_delayed', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_read_agent_stream_b', lambda *a, **k: None)  # new proc's reader
    monkeypatch.setattr(ar, '_read_agent_stream', lambda *a, **k: None)    # (Mode A)
    monkeypatch.setattr(ar, '_resolve_claude', lambda: 'claude')
    monkeypatch.setattr(ar, '_build_claude_flags', lambda *a, **k: [])
    monkeypatch.setattr(ar, '_fresh_context_for', lambda *a, **k: 'FRESH CONTEXT')
    monkeypatch.setattr(ar, '_sysprompt_file_args', lambda *a, **k: ([], None))
    monkeypatch.setattr(ar, '_log_agent_dispatch_pending', lambda *a, **k: None)
    monkeypatch.setattr(midturn_rollover, '_log_dir', lambda: tmp_path / 'midturn_log')

    activity = []
    monkeypatch.setattr(ar, '_log_agent_activity', lambda pid, line: activity.append(line))
    notified = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda pid, sid, child, summary: notified.append((pid, sid, summary)))

    spawned = []
    spawned_kwargs = []
    strays = []         # spawns whose cwd is not this test's project dir
    mode_a_spawn = []   # non-empty: a `-p` argv IS the Mode A roll, let it through
    new_proc = _Proc(pid=999999)

    def _popen(cmd, **kwargs):
        if cmd and cmd[0] == 'git':  # midturn_rollover._git shells out through Popen
            return _REAL_POPEN(cmd, **kwargs)
        if '-p' in cmd and not mode_a_spawn:  # Scribe/distiller one-shots fired by reader teardown
            raise FileNotFoundError('one-shot model calls are stubbed out')
        if str(kwargs.get('cwd')) != str(project_path):
            # Every spawn a roll makes runs in the session's cwd, which is this
            # test's own tmp project. Anything else is a stray from elsewhere.
            strays.append((cmd, kwargs.get('cwd'), threading.current_thread().name))
            raise AssertionError(f'stray spawn not owned by this test: {cmd!r}')
        spawned.append(cmd)
        spawned_kwargs.append(kwargs)
        return new_proc

    monkeypatch.setattr(ar.subprocess, 'Popen', _popen)

    respawn_threads = []
    real_start = threading.Thread.start

    def _tracking_start(self):
        if getattr(self._target, '__name__', '').startswith('_do_respawn'):
            respawn_threads.append(self)
        return real_start(self)

    monkeypatch.setattr(threading.Thread, 'start', _tracking_start)

    def join_respawns(timeout=10.0):
        """Wait for every post-roll respawn thread this test started."""
        for t in list(respawn_threads):
            t.join(timeout)
        alive = [t.name for t in respawn_threads if t.is_alive()]
        assert not alive, f'respawn thread(s) still running: {alive}'

    snapshot = dict(mc_state.agent_sessions)
    mc_state.agent_sessions.clear()
    try:
        yield {'join_respawns': join_respawns, 'strays': strays, 'ar': ar, 'reader': real_reader, 'reader_a': real_reader_a,
               'events': events, 'spawned_kwargs': spawned_kwargs, 'real_fresh': real_fresh, 'mode_a_spawn': mode_a_spawn,
               'sessions': mc_state.agent_sessions,
               'activity': activity, 'notified': notified, 'spawned': spawned,
               'new_proc': new_proc, 'tmp': tmp_path, 'pp': project_path,
               'CONFIG': mc_state.CONFIG}
    finally:
        try:
            join_respawns()
        finally:
            mc_state.agent_sessions.clear()
            mc_state.agent_sessions.update(snapshot)
    assert not strays, f'spawn(s) not owned by this test: {strays}'


def _session(proc, **extra):
    s = {
        'session_id': 'worker-1', 'project_id': 'p1', 'claude_session_id': CSID,
        'status': 'running', 'task': TASK, 'log_lines': [],
        'started_at': '2026-09-19T00:00:00Z', 'mode': 'B', 'proc': proc,
        'process_alive': True, 'stdin_lock': threading.Lock(),
        'last_output_time': 0.0, 'last_status_change_time': 0.0,
        'context_tokens': None, '_notify_session': 'spawner-1',
        'provider': 'claude',
        # The fresh-start load was already read, so a script's first big
        # reading is growth. Without it that reading IS the floor and the
        # threshold sits 60k above it.
        '_mt_fresh_floor': 30_000,
    }
    s.update(extra)
    return s


def _run_reader(env, lines_fn, session=None, proc=None, reader='reader', **extra):
    """Run a real reader (Mode B by default) over `lines_fn()` (a generator of
    stdout lines)."""
    proc = proc or _Proc(stdout=lines_fn())
    proc.stdout = lines_fn()
    session = session or _session(proc, **extra)
    session['proc'] = proc
    env['sessions']['worker-1'] = session
    env[reader](proc, session)
    return session


def test_character_limit_rolls_midturn_and_logs_effective_threshold(env, monkeypatch):
    monkeypatch.setitem(env['CONFIG'], 'context_rollover_by_character',
                        {'global:dave': 120_000})

    def lines():
        yield _assistant('tool1', 130_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines, character={'name': 'dave', 'scope': 'global'})
    assert _wait(lambda: len(env['spawned']) == 1)
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file)
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert rows[0]['threshold'] == 120_000
    assert rows[0]['context_tokens'] == 130_000


def test_crossing_mid_turn_rolls_once_at_a_tool_boundary(env):
    """Threshold crossed inside ONE turn (no message arrives): exactly one
    fresh spawn, and only AFTER the tool_result — never while t1 is in flight."""
    spawned_at_yield = {}

    def lines():
        yield _assistant('tool1', 120_000, 'm1')
        yield _tool_result('tool1')            # under threshold: no roll
        spawned_at_yield['under'] = len(env['spawned'])
        yield _assistant('tool2', 250_000, 'm2')   # crossed, tool call now in flight
        spawned_at_yield['in_flight'] = len(env['spawned'])
        yield _tool_result('tool2')            # boundary: roll here
        # everything after the roll is discarded by the reader (ownership gate)
        yield _assistant('tool3', 260_000, 'm3')
        yield _tool_result('tool3')

    session = _run_reader(env, lines)

    assert spawned_at_yield == {'under': 0, 'in_flight': 0}, spawned_at_yield
    assert _wait(lambda: len(env['spawned']) == 1), env['spawned']
    assert len(env['spawned']) == 1, 'must roll exactly once'
    assert '-r' not in env['spawned'][0], 'roll must start FRESH, not resume'
    assert [a for a in env['activity'] if 'Auto-fresh: context 250k' in a], env['activity']
    # MC session identity and spawner wiring survive the roll.
    assert env['sessions']['worker-1'] is session
    assert session['session_id'] == 'worker-1'
    assert session['_notify_session'] == 'spawner-1'
    assert _wait(lambda: session.get('proc') is env['new_proc'])
    assert '_mt_roll_requested' not in session
    # A second boundary check right after the roll must not roll again.
    env['ar']._maybe_midturn_roll(session)
    assert len(env['spawned']) == 1


def test_handoff_carries_task_git_state_and_recent_tool_calls(env):
    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines)
    assert _wait(lambda: env['new_proc'].stdin.written), 'fresh session got no prompt'
    prompt = json.loads(env['new_proc'].stdin.written[0])['message']['content']

    assert TASK in prompt, 'original task must be carried verbatim'
    assert str(env['pp']) in prompt
    assert 'Branch:' in prompt
    assert 'new_untracked_file.py' in prompt, 'git status --short missing'
    assert 'tracked.txt' in prompt and '1 file changed' in prompt, 'git diff --stat missing'
    assert 'Bash: echo tool1' in prompt, 'last tool calls missing'
    assert 'Background jobs' in prompt
    assert 'rolled over mid-task' in prompt


def test_roll_is_logged_to_a_durable_file(env):
    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines)
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file), 'no durable roll record written'
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]['session_id'] == 'worker-1'
    assert rows[0]['context_tokens'] == 250_000
    assert rows[0]['threshold'] == 200_000
    env['join_respawns']()   # the roll's respawn thread is this test's to finish
    assert len(env['spawned']) == 1


def test_roll_row_logs_character_model_provider_and_fresh_floor(env, monkeypatch):
    """MC-1178 prep, through the real reader + agent_interrupt (which calls
    begin_roll BEFORE record_roll): the row carries the segment that rolled."""
    _write_floor_transcript(env, monkeypatch, _assistant('tool1', 50_000, 'm1'))

    def lines():
        yield _assistant('tool1', 50_000, 'm1')     # first reading = fresh floor
        yield _tool_result('tool1')
        yield _assistant('tool2', 250_000, 'm2')
        yield _tool_result('tool2')

    _run_reader(env, lines, character={'name': 'dave', 'scope': 'global'},
                observed_model='claude-opus-x', _mt_fresh_floor=None)
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file)
    row = json.loads(log.read_text().splitlines()[0])
    assert (row['character'], row['model'], row['provider']) == \
        ('global:dave', 'claude-opus-x', 'claude')
    assert row['fresh_floor_tokens'] == 50_000
    assert row['working_room_tokens'] == 150_000
    env['join_respawns']()


def test_midturn_log_preserves_the_triggering_request_and_limit(env, monkeypatch):
    event = json.loads(_assistant('tool1', 250_000, 'trigger'))
    event['message']['model'] = 'claude-sonnet-5-5'
    _write_floor_transcript(env, monkeypatch, _assistant('earlier', 30_000, 'first'))
    transcript = env['tmp'] / f'{CSID}.jsonl'
    rows = transcript.read_text(encoding='utf-8').splitlines()
    request = {'type': 'api-request', 'sessionId': CSID, 'id': 'matched',
               'params': {'output_config': {'effort': 'medium'}}}
    assistant = dict(event, sessionId=CSID, requestRef='matched', perTurnEffort='low')
    rows += [json.dumps(request), json.dumps(assistant)]
    transcript.write_text('\n'.join(rows) + '\n', encoding='utf-8')

    def mutate_after_decision(session, **_):
        env['CONFIG']['context_rollover_tokens'] = 900_000
        session['model'] = 'opus'
        session['_mt_turn_prompt'] = None
        return True

    monkeypatch.setattr(env['ar'], '_maybe_checkpoint', mutate_after_decision)

    def lines():
        yield json.dumps(event) + '\n'
        yield _tool_result('tool1')

    session = _session(_Proc(), model='sonnet', requested_effort='high',
                       _mt_turn_prompt='answer this', _mt_fresh_floor=None)
    _run_reader(env, lines, session=session, proc=session['proc'])
    row = json.loads((env['tmp'] / 'midturn_log' / 'p1.jsonl').read_text().splitlines()[0])
    # The reader attached at the trigger call; the floor is the transcript's
    # first call (30k), so the limit is the computed one, not the 200k base.
    assert row['fresh_floor_tokens'] == 30_000
    assert (row['threshold'], row['threshold_reason']) == (120_000, 'computed:model_effort')
    assert row['requested_model'] == 'sonnet'
    assert row['canonical_model'] == 'claude-sonnet-5-5'
    assert row['effective_effort'] == 'medium'
    assert row['opening_prompt_unanswered'] is True
    assert row['trigger_type'] == 'midturn'


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
def test_reader_attached_after_first_call_does_not_invent_a_floor(env, monkeypatch, reader):
    """The late reading is never the floor; the transcript's own first call is
    (review F1/F2: unknown let the 100k pin back in after every restart)."""
    _write_floor_transcript(env, monkeypatch, _assistant('earlier', 85_000, 'first'))

    def lines():
        yield _assistant('late', 389_142, '146')

    session = _run_reader(env, lines, reader=reader, _mt_fresh_floor=None)
    assert session['context_tokens'] == 389_142
    assert session['_mt_fresh_floor'] == 85_000


def test_roll_and_native_change_clear_only_the_outgoing_floor(env):
    ar = env['ar']
    session = _session(_Proc())
    ar._note_claude_sid(session, CSID)
    assert session['_mt_fresh_floor'] == 30_000
    ar._mark_context_rolled(session, CSID)
    assert session['_mt_fresh_floor'] is None
    session['_mt_fresh_floor'] = 80_000
    ar._note_claude_sid(session, 'different-native-id')
    assert session['_mt_fresh_floor'] is None


def test_successor_verifies_its_own_first_call_after_transcript_flush(env, monkeypatch):
    proc = _Proc()
    session = _session(proc)
    env['ar']._midturn.begin_roll(session)

    def successor_line(text, tokens, call):
        line = json.loads(_assistant(text, tokens, call))
        line['session_id'] = 'successor'
        return json.dumps(line)

    def lines():
        first = successor_line('first', 84_000, 'new-first')
        yield first                      # transcript is not on disk yet
        assert session['_mt_fresh_floor'] is None
        _write_floor_transcript(env, monkeypatch, first)
        yield successor_line('next', 95_000, 'new-second')

    _run_reader(env, lines, session=session, proc=proc)
    assert session['_mt_fresh_floor'] == 84_000
    assert session['context_tokens'] == 95_000


def test_verified_floor_survives_enabling_midturn_and_resuming_the_same_segment(env, monkeypatch):
    first = _assistant('first', 84_000, 'first')
    _write_floor_transcript(env, monkeypatch, first)
    monkeypatch.setitem(env['CONFIG'], 'midturn_rollover_enabled', False)
    session = _run_reader(env, lambda: iter([first]), _mt_fresh_floor=None)
    assert session['_mt_fresh_floor'] == 84_000

    monkeypatch.setitem(env['CONFIG'], 'midturn_rollover_enabled', True)
    _run_reader(env, lambda: iter([_assistant('later', 100_000, 'later')]), session=session)
    assert session['_mt_fresh_floor'] == 84_000
    assert session['_mt_main_tokens'] == 100_000


def _write_floor_transcript(env, monkeypatch, assistant_line):
    assistant = json.loads(assistant_line)
    native = assistant['session_id']
    path = env['tmp'] / f'{native}.jsonl'
    assistant['sessionId'] = native
    assistant['parentUuid'] = 'prompt'
    assistant['message']['model'] = 'claude-fable-5-2'
    events = [
        {'sessionId': native, 'type': 'user', 'parentUuid': None,
         'uuid': 'prompt', 'message': {'content': 'opening prompt'}},
        assistant,
    ]
    path.write_text(''.join(json.dumps(event) + '\n' for event in events), encoding='utf-8')
    monkeypatch.setattr(env['ar']._agent_runtime, '_find_claude_transcript', lambda *_: path)


def test_journal_path_and_tool_result_heads_carried_across_roll(env):
    """MC-964 Step C: the fresh session's prompt carries the docs/_journal/
    file(s) this session wrote and the last tool_results' first lines. The
    plain transcript handoff (role/text turns only) drops tool_result content
    entirely and has no notion of which journal file already holds this
    task's log — exactly the gap that cost a prior roll its own measurements
    (docs/_journal/b2d85e51-memory-overhaul.md)."""
    def lines():
        yield _assistant_write('w1', 'docs/_journal/b2d85e51-memory-overhaul.md',
                               50_000, 'm1')
        yield _tool_result_text('w1', 'ok')
        yield _assistant('tool1', 100_000, 'm2')
        yield _tool_result_text('tool1', 'measured: 79.5% effectiveness\nsecond line')
        yield _assistant('tool2', 250_000, 'm3')
        yield _tool_result_text('tool2', 'canary rank None/42')

    _run_reader(env, lines)
    assert _wait(lambda: env['new_proc'].stdin.written), 'fresh session got no prompt'
    prompt = json.loads(env['new_proc'].stdin.written[0])['message']['content']

    assert 'docs/_journal/b2d85e51-memory-overhaul.md' in prompt
    assert 'measured: 79.5% effectiveness' in prompt
    assert 'canary rank None/42' in prompt
    assert 'second line' not in prompt, 'only the first line of a result is carried'


def test_background_job_output_file_and_fate_carried_across_roll(env, tmp_path):
    """MC-1149 phase 1: a run_in_background job's tool_result names its output
    file; the roll's state block must carry that path and say whether the
    job's process survived the tree kill, instead of the blanket "relaunch
    any that are still needed" that duplicated survivors (the fake CLI pid
    here has no descendants, so the honest answer is 'unknown')."""
    out = tmp_path / 'tasks' / 'bg1.output'
    out.parent.mkdir()
    out.write_text('41% ...', encoding='utf-8')
    bg_block = {'type': 'tool_use', 'id': 'bg1', 'name': 'Bash',
                'input': {'command': 'python -m pytest -q', 'run_in_background': True}}

    def lines():
        yield json.dumps({'type': 'assistant', 'session_id': CSID, 'message': {
            'id': 'm1', 'content': [bg_block],
            'usage': {'input_tokens': 100_000, 'cache_read_input_tokens': 0,
                      'cache_creation_input_tokens': 0, 'output_tokens': 10}}}) + '\n'
        yield _tool_result_text('bg1', f'Command running in background with ID: bg1. '
                                       f'Output is being written to: {out}. You will '
                                       f'be notified when it completes.')
        yield _assistant('tool2', 250_000, 'm2')
        yield _tool_result('tool2')

    _run_reader(env, lines)
    assert _wait(lambda: env['new_proc'].stdin.written), 'fresh session got no prompt'
    prompt = json.loads(env['new_proc'].stdin.written[0])['message']['content']

    assert 'relaunch any that are still needed' not in prompt
    assert str(out) in prompt and '7 bytes' in prompt
    assert 'process: unknown' in prompt
    assert '/api/project/p1/agent/worker-1/job' in prompt


def test_tool_result_heads_capped_oldest_dropped_first(env):
    """The rolling carry buffer is capped at TOOL_RESULT_CARRY_CAP_BYTES so a
    roll never inflates the fresh session's floor without bound (plan §7.3);
    when it's over budget the OLDEST entries drop, so a roll always carries
    the most recent evidence."""
    from mc import midturn_rollover
    session = _session(_Proc())
    for i in range(80):
        midturn_rollover.note_tool_result_text(session, 'Bash', f'result-{i}-' + 'x' * 100)
    entries = session['_mt_tool_result_heads']
    total = sum(len(e['tool']) + len(e['head']) for e in entries)
    assert total <= midturn_rollover.TOOL_RESULT_CARRY_CAP_BYTES
    assert entries[-1]['head'].startswith('result-79-'), 'newest entry must survive'
    assert not any(e['head'].startswith('result-0-') for e in entries), \
        'oldest entry must be the one dropped'


def test_scribe_checkpoint_forced_before_roll_and_flushed_flag_logged(env, monkeypatch):
    """Step C: before the interrupt path fires, the OUTGOING session's Scribe
    checkpoint is forced (force=True, never the async/debounced kind), and
    whatever it reports back is exactly what `scribe_flushed` in the durable
    roll log records."""
    calls = []

    def fake_checkpoint(session, force=False):
        calls.append((session.get('session_id'), force))
        return True

    monkeypatch.setattr(env['ar'], '_maybe_checkpoint', fake_checkpoint)

    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines)
    assert calls == [('worker-1', True)], calls

    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file)
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert rows[0]['scribe_flushed'] is True


def test_scribe_checkpoint_nothing_new_or_failure_logs_flushed_false(env, monkeypatch):
    """A checkpoint that had nothing new to flush, and one that raises
    outright, both surface as `scribe_flushed: False` — neither blocks the
    roll itself (best-effort, per the force=True docstring in memory.py)."""
    monkeypatch.setattr(env['ar'], '_maybe_checkpoint',
                        lambda session, force=False: False)

    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines)
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file)
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert rows[0]['scribe_flushed'] is False


def test_scribe_checkpoint_raising_does_not_block_the_roll(env, monkeypatch):
    def boom(session, force=False):
        raise RuntimeError('boom')

    monkeypatch.setattr(env['ar'], '_maybe_checkpoint', boom)

    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    _run_reader(env, lines)
    assert _wait(lambda: len(env['spawned']) == 1), 'roll must proceed despite the failure'
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert rows[0]['scribe_flushed'] is False


def test_spawner_callback_still_fires_after_the_roll(env):
    """The roll re-arms the completion callback for the fresh turn, and the
    child's `_notify_session` still points at the spawner, so when the rolled
    session finishes the spawner hears about it once."""
    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')

    session = _run_reader(env, lines)
    assert _wait(lambda: session.get('proc') is env['new_proc'])
    assert env['notified'] == [], 'roll itself must not report completion'

    env['ar']._maybe_notify_spawner(session, 'all done')
    assert env['notified'] == [('p1', 'spawner-1', 'all done')]
    env['ar']._maybe_notify_spawner(session, 'all done')
    assert len(env['notified']) == 1, 'callback is latched once per turn'


def test_flag_off_changes_nothing(env):
    env['CONFIG']['midturn_rollover_enabled'] = False

    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')
        yield _assistant('tool2', 300_000, 'm2')
        yield _tool_result('tool2')

    proc = _Proc()
    session = _session(proc)
    del session['_mt_fresh_floor']    # the helper's seed would trip the check below
    _run_reader(env, lines, session=session, proc=proc)
    time.sleep(0.2)
    assert env['spawned'] == []
    assert not [a for a in env['activity'] if 'Auto-fresh' in a]
    assert not (env['tmp'] / 'midturn_log').exists()
    assert not [k for k in session if k.startswith('_mt_')], \
        'flag off must not even record bookkeeping'
    assert session['proc'].stdin.written == []


def test_parallel_tool_calls_wait_for_every_result(env):
    """Two tool calls in one assistant turn: the first result arriving is NOT
    a boundary — the second call is still running."""
    ar = env['ar']
    session = _session(_Proc())
    env['sessions']['worker-1'] = session
    session['_mt_main_tokens'] = 250_000
    ar._midturn.note_tool_use(session, {'type': 'tool_use', 'id': 'a', 'name': 'Read',
                                        'input': {'file_path': 'x'}})
    ar._midturn.note_tool_use(session, {'type': 'tool_use', 'id': 'b', 'name': 'Read',
                                        'input': {'file_path': 'y'}})
    ar._midturn.note_tool_results(session, [{'type': 'tool_result', 'tool_use_id': 'a'}])
    assert not ar._midturn.should_roll(session, _over)
    ar._midturn.note_tool_results(session, [{'type': 'tool_result', 'tool_use_id': 'b'}])
    assert ar._midturn.should_roll(session, _over)


def test_non_claude_and_unknown_tokens_never_roll(env):
    ar = env['ar']
    s = _session(_Proc(), _mt_main_tokens=250_000, provider='gemini')
    assert not ar._midturn.should_roll(s, _over)
    s = _session(_Proc(), _mt_main_tokens=None)
    assert not ar._midturn.should_roll(s, _over)
    env['CONFIG']['context_rollover_tokens'] = 0
    s = _session(_Proc(), _mt_main_tokens=999_999)
    assert not ar._midturn.should_roll(s, _over)


# --- Review fixes (b5fa971 review, 2026-09-18) --------------------------------

def _tool_use_block(tid, name='Bash'):
    return {'type': 'tool_use', 'id': tid, 'name': name, 'input': {'command': 'x'}}


def _roll_lines():
    yield _assistant('tool1', 250_000, 'm1')
    yield _tool_result('tool1')


def test_finding1_roll_keeps_the_steward_task_for_the_context_rebuild(env, monkeypatch):
    """`_fresh_context_for` is NOT stubbed here. A roll's `message` is the canned
    ROLL_MESSAGE; the rebuild used to key `is_unattended_task` (and the read
    floor / positions) on it, so a steward cycle came back as an ATTENDED
    consumer of unattended-origin artifacts (CLAUDE.md learning rail 2)."""
    ar = env['ar']
    monkeypatch.setattr(ar, '_fresh_context_for', env['real_fresh'])
    seen = []

    def _floor(pid, task, topk, consumer_unattended=False):
        seen.append({'task': task, 'consumer_unattended': consumer_unattended})
        return []

    monkeypatch.setattr(ar._distiller, 'exploration_read_floor', _floor)
    steward_task = '[Steward cycle] Review the backlog and pick the next goal.'

    _run_reader(env, _roll_lines, task=steward_task)
    assert _wait(lambda: env['spawned']), 'roll did not spawn a fresh session'
    assert seen, 'read floor was never consulted on the rebuild'
    assert seen[0]['task'] == steward_task, seen
    assert seen[0]['consumer_unattended'] is True, seen


def test_finding2_kill_mid_tool_does_not_block_a_later_roll(env):
    """A proc killed with a tool call in flight never delivers its tool_result.
    That id used to stay in `_mt_pending_tools` forever, so `should_roll` was
    False for the rest of the session and the original bug came back silently."""
    ar = env['ar']
    session = _session(_Proc(pid=111))
    env['sessions']['worker-1'] = session
    ar._midturn.note_tool_use(session, _tool_use_block('orphan'))       # in flight...
    assert session['_mt_pending_tools'] == {'orphan'}
    # ...then the process is replaced (user interrupt / stop+resume / guardian).
    _run_reader(env, _roll_lines, session=session, proc=_Proc(pid=222))
    assert _wait(lambda: len(env['spawned']) == 1), \
        'orphaned tool id from the killed proc blocked the roll'


def test_finding3_mode_a_roll_with_a_huge_task_keeps_the_prompt_off_the_command_line(env):
    """cmd.exe caps a command line at 8191 chars. The Mode A roll passed the
    handoff + task (uncapped) + git state via `-p <msg>`."""
    big_task = 'Investigate the flaky importer. ' + ('detail ' * 3000)   # ~21k chars
    assert len(big_task) > 10_000

    env['mode_a_spawn'].append(True)
    session = _run_reader(env, _roll_lines, reader='reader_a', mode='A', task=big_task)
    assert _wait(lambda: len(env['spawned']) == 1), env['spawned']
    cmd = env['spawned'][0]
    assert sum(len(c) + 1 for c in cmd) < 8191, f'command line is {sum(len(c) for c in cmd)} chars'
    assert not any(big_task in c for c in cmd)
    assert env['spawned_kwargs'][0]['stdin'] == subprocess.PIPE
    assert _wait(lambda: env['new_proc'].stdin.written), 'prompt never written to stdin'
    written = ''.join(env['new_proc'].stdin.written)
    assert big_task in written
    assert 'Mid-task rollover state' in written
    assert session['session_id'] == 'worker-1'


def test_finding4_state_is_collected_after_the_kill_not_before(env, monkeypatch):
    """Three git calls (10s timeout each) ran on the reader thread while the old
    proc was still alive, so the roll could land mid tool call."""
    ar = env['ar']
    real = ar._midturn.build_state_block

    def _spy(session, cwd):
        env['events'].append('state')
        return real(session, cwd)

    monkeypatch.setattr(ar._midturn, 'build_state_block', _spy)
    _run_reader(env, _roll_lines)
    assert _wait(lambda: len(env['spawned']) == 1)
    assert env['events'] == ['kill', 'state'], env['events']


def test_finding4_a_roll_decided_before_a_newer_interrupt_is_dropped(env):
    """The reader decides to roll, then a user interrupt lands and replaces the
    process before the roll reaches the project lock. The stale roll must not
    kill the newer process or overwrite its turn."""
    ar = env['ar']
    old, newer = _Proc(pid=1), _Proc(pid=2)
    session = _session(newer, _mt_main_tokens=250_000)   # session already moved on
    env['sessions']['worker-1'] = session
    ar._maybe_midturn_roll(session, old)                  # the stale reader's call
    assert env['spawned'] == [] and env['events'] == []
    assert '_interrupting' not in session and '_mt_roll_requested' not in session
    assert session.get('_mt_roll_failures', 0) == 0, 'a superseded roll is not a failure'
    # An interrupt already in flight is dropped the same way.
    session2 = _session(old, _mt_main_tokens=250_000, _interrupting=True)
    env['sessions']['worker-1'] = session2
    payload, status = ar.agent_interrupt('p1', _internal={
        'session_id': 'worker-1', 'message': 'm', 'midturn': True, 'proc': old,
        'tokens': 250_000, 'build_state': lambda cwd: ''})
    assert status == 409 and env['spawned'] == [] and env['events'] == []


def test_finding5_failure_before_the_kill_does_not_leave_the_session_gated(env, monkeypatch):
    """`_interrupting` used to be set BEFORE the turn-start call (rearm or,
    since MC-970, `_advance_delegation_turn` for a mid-turn roll), which
    writes the delegation DB and can raise. Left set, the still-live old reader
    is gated out of every status write: stuck 'running', spawner never told."""
    ar = env['ar']

    def _boom(session):
        raise RuntimeError('delegation db locked')

    monkeypatch.setattr(ar, '_advance_delegation_turn', _boom)
    old = _Proc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ar._maybe_midturn_roll(session, old)
    assert '_interrupting' not in session
    assert '_mt_roll_requested' not in session
    assert ar._session_owned_by(session, old), 'old reader must still own the session'
    assert env['events'] == [] and env['spawned'] == []
    assert session['status'] == 'running'
    assert not [l for l in session['log_lines'] if 'rolled over' in l]
    assert session['_mt_roll_failures'] == 1


def test_finding6_no_reroll_loop_when_the_fresh_prefix_is_over_the_threshold(env):
    """threshold below the fresh session's own size: every tool boundary would
    roll again, forever. Re-rolling needs real growth over the fresh figure."""
    mt = env['ar']._midturn
    over = lambda tokens, session: True    # the growth gate alone is under test
    session = _session(_Proc())
    mt.begin_roll(session)                       # a roll just happened
    mt.note_call_tokens(session, 250_000)        # fresh session reports 250k already
    mt.note_tool_use(session, _tool_use_block('a'))
    mt.note_tool_results(session, [{'type': 'tool_result', 'tool_use_id': 'a'}])
    assert not mt.should_roll(session, over), 'rolled again with zero growth'
    mt.note_call_tokens(session, 250_000 + mt.MIN_GROWTH_TOKENS - 1)
    assert not mt.should_roll(session, over)
    mt.note_call_tokens(session, 250_000 + mt.MIN_GROWTH_TOKENS)
    assert mt.should_roll(session, over)


def test_finding6_repeated_failed_rolls_stop_being_attempted(env):
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc(), _mt_main_tokens=250_000,
                       _mt_roll_failures=mt.MAX_ROLL_FAILURES)
    assert not mt.should_roll(session, over)


def test_low_roll_is_fresh_even_when_the_token_recheck_would_say_no(env):
    """The interrupt path re-ran `_auto_fresh_trigger`; with `context_tokens`
    unknown/stale it fell to the byte check (False here) and RESUMED, silently
    dropping the state block. A mid-task roll must force the fresh branch."""
    ar = env['ar']
    old = _Proc(pid=1)
    session = _session(old, context_tokens=None, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ar._maybe_midturn_roll(session, old)
    assert _wait(lambda: len(env['spawned']) == 1)
    assert '-r' not in env['spawned'][0], 'resumed instead of starting fresh'
    assert _wait(lambda: env['new_proc'].stdin.written)
    assert 'Mid-task rollover state' in env['new_proc'].stdin.written[0]


def test_low_subagent_tokens_do_not_trigger_the_parents_roll(env):
    """A Task subagent streams through the same reader; its usage is its own
    context. The Task tool_result boundary was judged on the subagent's 250k."""
    def lines():
        yield _assistant('toolTask', 100_000, 'm1')                    # parent: 100k
        yield _assistant('toolSub', 250_000, 'm2', parent='toolTask')  # subagent: 250k
        yield _tool_result('toolSub', parent='toolTask')
        yield _tool_result('toolTask')                                 # boundary

    session = _run_reader(env, lines)
    time.sleep(0.2)
    assert env['spawned'] == []
    assert session['_mt_main_tokens'] == 100_000
    assert session['context_tokens'] == 250_000, 'flag-off figure must be unchanged'


def test_low_results_for_calls_started_before_the_flag_are_not_boundaries(env):
    mt = env['ar']._midturn
    session = _session(_Proc(), _mt_main_tokens=250_000)
    assert mt.note_tool_results(
        session, [{'type': 'tool_result', 'tool_use_id': 'started-before-flag'}]) is False


def test_low_toggling_the_flag_off_and_on_drops_stale_pending_ids(env):
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc(), _mt_main_tokens=250_000, claude_session_id=CSID)
    mt.note_tool_use(session, _tool_use_block('a'))
    env['CONFIG']['midturn_rollover_enabled'] = False
    mt.note_tool_results(session, [{'type': 'tool_result', 'tool_use_id': 'a'}])  # unseen
    env['CONFIG']['midturn_rollover_enabled'] = True
    assert mt.should_roll(session, over), 'stale id from before the toggle blocked the roll'


def test_n1_interrupting_is_raised_before_the_rearm_runs(env, monkeypatch):
    """The turn-start call clears/advances the notify latch bookkeeping. If the
    old reader (another thread on the HTTP path) can still deliver a turn-end
    notify during it, the spawner gets the old reply under the new turn and
    never hears the real one. So the flag must already be up when that call
    runs.

    MC-970: a mid-turn roll is Clayrune's OWN mechanical respawn of a turn
    already in flight, not a human or agent decision to start a new one -- so
    it goes through `_advance_delegation_turn` (bookkeeping only), not
    `_rearm_notify_for_new_turn` (which would force-clear a latch this roll
    has no business touching; see agent_interrupt's `_start_new_turn`)."""
    ar = env['ar']
    seen = []
    monkeypatch.setattr(ar, '_advance_delegation_turn',
                        lambda s, **k: seen.append(s.get('_interrupting')))
    old = _Proc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ar._maybe_midturn_roll(session, old)
    assert seen == [True]
    env['join_respawns']()
    assert len(env['spawned']) == 1


# --- N2 (re-review of 639adc0): failed rolls back off, and give-up is visible ---

def _failed_attempt_at(mt, over, session, tokens):
    """Drive one attempt the way `_maybe_midturn_roll` does: should_roll says
    yes, the interrupt path fails and bumps `_mt_roll_failures`."""
    session['_mt_main_tokens'] = tokens
    assert mt.should_roll(session, over), f'expected an attempt at {tokens}'
    session['_mt_roll_failures'] = session.get('_mt_roll_failures', 0) + 1


def test_n2_failed_roll_waits_for_growth_before_the_next_attempt(env):
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc())
    _failed_attempt_at(mt, over, session, 250_000)
    # The very next tool boundary (no growth) used to retry at once.
    assert not mt.should_roll(session, over)
    session['_mt_main_tokens'] = 250_000 + mt.MIN_GROWTH_TOKENS - 1
    assert not mt.should_roll(session, over)
    session['_mt_main_tokens'] = 250_000 + mt.MIN_GROWTH_TOKENS
    assert mt.should_roll(session, over)


def test_n2_three_back_to_back_boundaries_do_not_exhaust_the_retries(env):
    """One brief fault (agent_log locked) spans many tool boundaries. Before
    the back-off, MAX_ROLL_FAILURES of them in a row disabled rollover."""
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc())
    _failed_attempt_at(mt, over, session, 250_000)
    for _ in range(10):
        session['_mt_main_tokens'] += 500       # boundaries during the fault
        assert not mt.should_roll(session, over)
    assert session['_mt_roll_failures'] == 1
    assert not session.get('_mt_gave_up')


def test_n2_giving_up_is_visible_once_in_the_session_log_and_the_durable_log(env):
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc())
    tokens = 250_000
    for _ in range(mt.MAX_ROLL_FAILURES):
        _failed_attempt_at(mt, over, session, tokens)
        tokens += mt.MIN_GROWTH_TOKENS
    session['_mt_main_tokens'] = tokens
    assert not mt.should_roll(session, over)
    assert not mt.should_roll(session, over), 'a second look must not re-announce'
    notes = [l for l in session['log_lines'] if 'gave up' in l]
    assert len(notes) == 1, session['log_lines']
    assert str(mt.MAX_ROLL_FAILURES) in notes[0]
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    rows = [json.loads(l) for l in log.read_text().splitlines()]
    assert [r['event'] for r in rows] == ['gave_up']
    assert rows[0]['failures'] == mt.MAX_ROLL_FAILURES
    assert rows[0]['session_id'] == 'worker-1'


def test_n2_a_committed_roll_clears_the_back_off_state(env):
    mt = env['ar']._midturn
    over = _over
    session = _session(_Proc())
    _failed_attempt_at(mt, over, session, 250_000)
    assert not mt.should_roll(session, over)    # observes the failure
    mt.begin_roll(session)
    for k in ('_mt_seen_failures', '_mt_fail_tokens', '_mt_gave_up'):
        assert k not in session
    assert session['_mt_roll_failures'] == 0


# ── MC-1088: user messages absorbed mid-turn must survive a roll ─────────────

def _roll_prompt(env, session_fn):
    """Run a roll over a scripted turn, return the fresh session's first prompt.
    `session_fn(session)` runs between the first tool boundary and the one that
    crosses the threshold, i.e. while the turn is still running."""
    proc = _Proc()
    session = _session(proc)

    def lines():
        yield _assistant('tool1', 100_000, 'm1')
        yield _tool_result('tool1')
        session_fn(session)
        yield _assistant('tool2', 250_000, 'm2')
        yield _tool_result('tool2')

    _run_reader(env, lines, session=session, proc=proc)
    assert _wait(lambda: env['new_proc'].stdin.written), 'fresh session got no prompt'
    return json.loads(env['new_proc'].stdin.written[0])['message']['content']


def test_mc1088_roll_carries_midturn_user_messages_verbatim_and_first(env):
    """Ron's 2026-10-12 incident: two messages absorbed into a running turn,
    then a roll rebuilt the session from the first prompt alone."""
    from mc import midturn_rollover as mt
    first, second = 'what happens with this msg?', 'which was sent mid run'

    def steer(session):
        mt.note_user_message(session, first, mid_turn=True)
        mt.note_user_message(session, second, mid_turn=True)

    prompt = _roll_prompt(env, steer)
    head = '--- Unanswered user messages (answer these first) ---'
    assert head in prompt
    assert first in prompt and second in prompt, 'mid-turn messages must be verbatim'
    assert prompt.index(first) < prompt.index(second)
    assert prompt.index(head) < prompt.index('--- First message of this chat'), \
        'unanswered messages must come before the original task'
    assert '--- Latest user message (current direction) ---\n' + second in prompt, \
        'the latest message differs from the original task and must be shown'
    assert TASK in prompt


def test_mc1088_roll_without_midturn_messages_says_none(env):
    prompt = _roll_prompt(env, lambda session: None)
    assert ('--- Unanswered user messages (answer these first) ---\n(none)'
            in prompt)
    assert '--- Latest user message (current direction) ---' in prompt


def test_mc1088_latest_message_is_current_and_distinct_from_unanswered(env):
    from mc import midturn_rollover as mt
    p = _roll_prompt(env, lambda s: mt.note_user_message(s, 'yes please'))
    # It opened the turn being rolled, so it is quoted once, in the first
    # section; the latest-message section points there.
    assert 'NOT answered yet; finish it) ---\nyes please\n' in p
    assert p.count('yes please') == 1
    assert ('--- Latest user message (current direction) ---\n(the message this '
            'turn was answering' in p)
    assert '(none)' in p.split('--- First message of this chat')[0], \
        'a non-mid-turn message is the latest message but not unanswered'


def test_mc1088_messages_clear_on_result_and_flag_off(env):
    from mc import midturn_rollover as mt
    s = {}
    for i in range(8):
        mt.note_user_message(s, f'm{i}', mid_turn=True)
    assert [m['text'] for m in s['_mt_unanswered_msgs']] == \
        [f'm{i}' for i in range(8)], 'all unanswered instructions kept'

    mt.note_user_message(s, 'x' * 10_000, mid_turn=True)
    assert s['_mt_latest_user_msg'] == 'x' * 10_000
    assert s['_mt_unanswered_msgs'][-1]['text'] == 'x' * 10_000

    mt.note_turn_complete(s)
    assert '_mt_unanswered_msgs' not in s, 'a turn result answers what it absorbed'

    off = {}
    env['CONFIG']['midturn_rollover_enabled'] = False
    mt.note_user_message(off, 'ignored', mid_turn=True)
    assert off == {}


def test_mc1088_result_event_clears_unanswered_messages(env, monkeypatch):
    from mc import midturn_rollover as mt
    # The result branch also fires the web-push hook, which would generate a
    # real VAPID key file (icacls) -- not what this test is about.
    monkeypatch.setattr(env['ar'], '_handle_push_signal', lambda *a, **k: None)
    proc = _Proc()
    session = _session(proc)
    mt.note_user_message(session, 'steered in', mid_turn=True)
    result = json.dumps({'type': 'result', 'subtype': 'success', 'session_id': CSID,
                         'is_error': False, 'result': 'done'}) + '\n'
    _run_reader(env, lambda: iter([result]), session=session, proc=proc)
    assert not session.get('_mt_unanswered_msgs')


# MC-1089: carry once after text, but retry if the fresh process never speaks.

def _mc1089_carried_session(env):
    mt = env['ar']._midturn
    prompt = _roll_prompt(
        env, lambda s: mt.note_user_message(s, 'TEST-A', mid_turn=True))
    session = env['sessions']['worker-1']
    assert 'TEST-A' in prompt
    assert session['_mt_unanswered_msgs'][0]['carried'] is True
    return session


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
def test_mc1089_postroll_text_clears_carried_messages(env, reader):
    session = _mc1089_carried_session(env)
    _run_reader(env, lambda: iter([_assistant('answer to TEST-A', 100_000, 'm3')]),
                session=session, proc=env['new_proc'], reader=reader)
    assert session['_mt_unanswered_msgs'] == []


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
def test_mc1089_messages_after_roll_survive_text_and_next_roll(env, reader):
    session = _mc1089_carried_session(env)
    mt = env['ar']._midturn
    mt.note_user_message(session, 'TEST-B', mid_turn=True)

    def lines():
        yield _assistant('answer to TEST-A', 100_000, 'm3')
        assert [m['text'] for m in session['_mt_unanswered_msgs']] == ['TEST-B']
        mt.note_user_message(session, 'TEST-C', mid_turn=True)
        yield _assistant('continuing the task', 110_000, 'm4')

    _run_reader(env, lines, session=session, proc=env['new_proc'], reader=reader)
    assert [m['text'] for m in session['_mt_unanswered_msgs']] == ['TEST-B', 'TEST-C']
    assert all(not m.get('carried') for m in session['_mt_unanswered_msgs'])
    prompt = mt.build_roll_state_block(session, env['pp'])
    unanswered = prompt.split('--- Latest user message ---')[0]
    assert 'TEST-A' not in unanswered
    assert 'TEST-B' in unanswered and 'TEST-C' in unanswered


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
def test_mc1089_roll_without_assistant_text_recarries(env, reader):
    session = _mc1089_carried_session(env)

    def lines():
        yield _assistant('tool3', 250_000, 'm3')  # fresh baseline
        yield _tool_result('tool3')
        yield _assistant('tool4', 320_000, 'm4')  # past fresh floor + 60k
        yield _tool_result('tool4')

    _run_reader(env, lines, session=session, proc=env['new_proc'], reader=reader)
    env['join_respawns']()
    assert len(env['spawned']) == 2
    prompt = json.loads(env['new_proc'].stdin.written[-1])['message']['content']
    assert '--- Unanswered user messages (answer these first) ---' in prompt
    assert 'TEST-A' in prompt.split('--- Latest user message ---')[0]
    assert session['_mt_unanswered_msgs'][0]['carried'] is True


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
@pytest.mark.parametrize('output', ['tool3', '', '   ', 'subagent text'])
def test_mc1089_only_nonempty_main_text_retires_carried_messages(env, reader, output):
    session = _mc1089_carried_session(env)
    parent = 'parent-tool' if output == 'subagent text' else None
    _run_reader(env, lambda: iter([_assistant(output, 100_000, 'm3', parent)]),
                session=session, proc=env['new_proc'], reader=reader)
    assert [m['text'] for m in session['_mt_unanswered_msgs']] == ['TEST-A']
    assert session['_mt_unanswered_msgs'][0]['carried'] is True


@pytest.mark.parametrize('reader', ['reader', 'reader_a'])
@pytest.mark.parametrize('stale', ['interrupting', 'replaced'])
def test_mc1089_dying_process_text_does_not_retire_carried_messages(env, reader, stale):
    """The roll kills the old process in the background, so it can still have
    text buffered after the respawn stamped the carried messages. That text
    never answered them; the readers' per-line ownership check must drop it."""
    session = _mc1089_carried_session(env)

    def lines():
        if stale == 'interrupting':
            session['_interrupting'] = True
        else:
            session['proc'] = env['new_proc']
        yield _assistant('late text from the dying process', 100_000, 'm3')

    _run_reader(env, lines, session=session, proc=_Proc(), reader=reader)
    assert [m['text'] for m in session['_mt_unanswered_msgs']] == ['TEST-A']
    assert session['_mt_unanswered_msgs'][0]['carried'] is True


def test_mc1089_rendering_alone_does_not_stamp_messages(env):
    mt = env['ar']._midturn
    session = {}
    mt.note_user_message(session, 'TEST-A', mid_turn=True)
    assert 'TEST-A' in mt.build_state_block(session, env['pp'])
    mt.note_assistant_text(session)
    assert [m['text'] for m in session['_mt_unanswered_msgs']] == ['TEST-A']
    assert not session['_mt_unanswered_msgs'][0].get('carried')


def test_mc1089_assistant_text_helper_logs_errors_without_raising(env, monkeypatch):
    mt = env['ar']._midturn
    logged = []
    monkeypatch.setattr(mt, '_log', logged.append)
    session = {'_mt_unanswered_msgs': [None]}
    mt.note_assistant_text(session)
    assert len(logged) == 1
    assert 'note_assistant_text failed:' in logged[0]
    assert session['_mt_unanswered_msgs'] == [None]


# ── Guardian vs. the roll's handoff (2026-11-03, Quill 21bfe649c77f) ─────────
# agent_interrupt kills the old proc on purpose, then builds the handoff and
# assigns the new proc on another thread. The guardian's State 1 read the
# killed proc as dead, flipped the live session to 'error', and the Floor
# (which lists only running/idle) dropped it. Nothing put it back.

class _DeadProc(_Proc):
    def poll(self):
        return 1


def _tick_guardian_mid_handoff(env, monkeypatch, session, *, force_error=False):
    """Run a guardian tick from inside the respawn thread, while the old (dead)
    proc is still session['proc'] -- the exact window the incident hit."""
    ar = env['ar']
    ticks = []
    monkeypatch.setattr(ar, '_pid_is_alive', lambda pid: False)

    def _ctx(*a, **k):
        if session.get('proc') is not env['new_proc']:
            if force_error:
                # What the pre-fix guardian did; also stands for a window that
                # expired (_RESPAWN_WINDOW_MAX_S) before the new proc landed.
                session['status'] = 'error'
            else:
                ar._guardian_check_session('worker-1', session, time.time() + 10)
            ticks.append(session['status'])
        return 'FRESH CONTEXT'

    monkeypatch.setattr(ar, '_fresh_context_for', _ctx)
    return ticks


def _floor_lists(session):
    return session.get('status') in ('running', 'idle')  # floor_routes.py:437


def test_guardian_tick_mid_handoff_leaves_a_rolling_session_running(env, monkeypatch):
    ar = env['ar']
    old = _DeadProc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ticks = _tick_guardian_mid_handoff(env, monkeypatch, session)

    ar._maybe_midturn_roll(session, old)
    env['join_respawns']()

    assert ticks == ['running'], 'guardian ticked mid-handoff and must have left it running'
    assert session['proc'] is env['new_proc']
    assert session['status'] == 'running' and _floor_lists(session)
    assert not [l for l in session['log_lines'] if 'found dead' in l]
    for k in ('_respawn_in_flight', '_interrupting', '_mt_roll_requested'):
        assert k not in session


def test_successful_respawn_reasserts_running_over_a_stale_error(env, monkeypatch):
    ar = env['ar']
    old = _DeadProc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ticks = _tick_guardian_mid_handoff(env, monkeypatch, session, force_error=True)

    ar._maybe_midturn_roll(session, old)
    env['join_respawns']()

    assert ticks == ['error']
    assert session['proc'] is env['new_proc']
    assert session['status'] == 'running' and _floor_lists(session)
    assert session['process_alive'] is True


def test_failed_respawn_closes_the_handoff_window_and_ends_in_error(env, monkeypatch):
    ar = env['ar']
    old = _DeadProc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session

    def _popen(cmd, **kwargs):
        if cmd and cmd[0] == 'git':
            return _REAL_POPEN(cmd, **kwargs)
        raise OSError('cannot spawn')

    monkeypatch.setattr(ar.subprocess, 'Popen', _popen)
    ar._maybe_midturn_roll(session, old)
    env['join_respawns']()

    assert session['status'] == 'error'
    for k in ('_respawn_in_flight', '_interrupting'):
        assert k not in session


def test_a_really_dead_process_after_the_roll_still_goes_to_error(env, monkeypatch):
    ar = env['ar']
    old = _DeadProc(pid=1)
    session = _session(old, _mt_main_tokens=250_000)
    env['sessions']['worker-1'] = session
    ar._maybe_midturn_roll(session, old)
    env['join_respawns']()
    assert session['status'] == 'running' and session['proc'] is env['new_proc']

    monkeypatch.setattr(ar, '_pid_is_alive', lambda pid: False)
    monkeypatch.setattr(env['new_proc'], 'poll', lambda: 1, raising=False)
    ar._guardian_check_session('worker-1', session, time.time() + 10)

    assert session['status'] == 'error'


# ── Non-Claude interrupt vs. the guardian (follow-up to the above) ───────────
# agent_interrupt's non-Claude branch kills the old proc and spawns the new one
# inside runtime.write_followup, all under get_manager(project_id).lock. That
# is why it needs no `_respawn_in_flight` window: the guardian's State 1 /
# State 7 re-check `session.get('proc') is not proc` UNDER that lock, so a tick
# that read the killed old proc blocks until write_followup has swapped in the
# new one and then backs off. (The Claude branch releases the lock before the
# new proc exists -- hence its window.) These pin that the lock is what holds.

class _FakeRuntime:
    """write_followup = what every Mode A runtime does: kill the old proc, then
    (slowly) assign a new one and set status running -- all inline."""

    def __init__(self, session, new_proc, on_old_dead=None, swap=True):
        self.session, self.new_proc = session, new_proc
        self.on_old_dead, self.swap = on_old_dead, swap

    def write_followup(self, handle, message, attachments=None):
        self.session['proc'].dead = True      # old proc killed on purpose
        if self.on_old_dead:
            self.on_old_dead()
        if self.swap:
            self.session['proc'] = self.new_proc
            self.session['status'] = 'running'
            self.session['last_status_change_time'] = time.time()
            self.session['process_alive'] = True


class _KillableProc(_Proc):
    dead = False

    def poll(self):
        return 1 if self.dead else None


def _wire_non_claude_interrupt(env, monkeypatch, session, runtime):
    ar = env['ar']
    env['sessions']['worker-1'] = session
    monkeypatch.setattr(ar._agent_runtime, 'get_runtime', lambda name: runtime)
    monkeypatch.setattr(ar._native_followup_context, 'refresh_stash', lambda *a, **k: None)
    monkeypatch.setattr(ar._native_followup_context, 'message_for_turn',
                        lambda p, s, m: m)
    monkeypatch.setattr(ar, '_mode_a_token_rollover', lambda *a: a[-1])
    monkeypatch.setattr(ar, '_bridge_images_for_blind_model', lambda m, *a, **k: m)
    monkeypatch.setattr(ar, '_pid_is_alive', lambda pid: False)


# The tick runs 3s ahead: 10s quiet = 13s reaches the guardian's State 1 (>2s);
# 60s quiet = 63s reaches State 7 (>15s) first. Each re-checks `proc` under the lock.
@pytest.mark.parametrize('quiet_for', [10, 60], ids=['state1', 'state7'])
@pytest.mark.parametrize('provider', ['gemini', 'codex', 'qwen'])
def test_guardian_tick_during_non_claude_interrupt_leaves_session_running(
        env, monkeypatch, provider, quiet_for):
    ar = env['ar']
    old = _KillableProc(pid=1)
    session = _session(old, provider=provider, mode='A', claude_session_id='',
                       last_status_change_time=time.time() - quiet_for)
    guardian = []

    def _tick_from_another_thread():
        # The guardian is its own thread. It has read the killed old proc as
        # `proc` and reaches the lock while write_followup still holds it.
        t = threading.Thread(target=lambda: ar._guardian_check_session(
            'worker-1', session, time.time() + 3), name='guardian-tick')
        guardian.append(t)
        t.start()
        time.sleep(0.3)     # long enough to read the dead proc and block on the lock

    rt = _FakeRuntime(session, _KillableProc(pid=2), on_old_dead=_tick_from_another_thread)
    _wire_non_claude_interrupt(env, monkeypatch, session, rt)

    payload, status = ar.agent_interrupt('p1', _internal={
        'session_id': 'worker-1', 'message': 'new instruction'})
    for t in guardian:
        t.join(5)

    assert (status, payload['ok']) == (200, True)
    assert guardian and not guardian[0].is_alive()
    assert session['proc'] is rt.new_proc
    assert session['status'] == 'running' and _floor_lists(session)
    assert not [l for l in session['log_lines'] if 'found dead' in str(l)]


def test_non_claude_process_that_really_dies_after_interrupt_still_goes_to_error(
        env, monkeypatch):
    ar = env['ar']
    old = _KillableProc(pid=1)
    session = _session(old, provider='gemini', mode='A', claude_session_id='',
                       last_status_change_time=time.time() - 60)
    new = _KillableProc(pid=2)
    rt = _FakeRuntime(session, new)
    _wire_non_claude_interrupt(env, monkeypatch, session, rt)
    ar.agent_interrupt('p1', _internal={'session_id': 'worker-1', 'message': 'go'})
    assert session['status'] == 'running' and session['proc'] is new

    new.dead = True     # the NEW process dies on its own, later
    ar._guardian_check_session('worker-1', session, time.time() + 10)

    assert session['status'] == 'error'
    assert [l for l in session['log_lines'] if 'found dead' in str(l)]



def test_model_rollover_waits_for_cost_optimum_and_logs_it(env, monkeypatch):
    _write_floor_transcript(env, monkeypatch, _assistant('tool1', 90_000, 'm1'))

    def lines():
        yield _assistant('tool1', 90_000, 'm1')
        yield _tool_result('tool1')
        yield _assistant('tool2', 210_000, 'm2')
        yield _tool_result('tool2')
        yield _assistant('tool3', 300_000, 'm3')
        yield _tool_result('tool3')

    _run_reader(env, lines, model='claude-fable-5-2', _mt_fresh_floor=None)
    log = env['tmp'] / 'midturn_log' / 'p1.jsonl'
    assert _wait(log.is_file)
    row = json.loads(log.read_text().splitlines()[0])
    assert row['context_tokens'] == 300_000
    assert row['threshold'] == 290_000 and row['threshold_reason'] == 'computed:model'
    env['join_respawns']()
    assert len(env['spawned']) == 1


def test_ap40_first_message_is_the_current_task_when_nothing_later_was_recorded(monkeypatch):
    from mc import midturn_rollover as mt
    # A dispatched one-prompt worker never gets note_user_message, so its only
    # brief must not be labelled "historical; may be long finished".
    monkeypatch.setattr(mt, '_git', lambda *a: '(clean)')
    block = mt.build_state_block({'task': 'build the thing'}, '.')
    assert 'historical; may be long finished' not in block
    assert '--- First message of this chat (the current task' in block
    assert 'build the thing' in block


_INFLIGHT = '--- Message this turn was answering when the roll happened'


def test_roll_keeps_the_prompt_in_flight_ahead_of_a_midturn_steer(env):
    """2026-11-25: the steer became the only current direction and the message
    the turn was answering appeared nowhere in the state block."""
    from mc import midturn_rollover as mt

    def during_turn(s):
        mt.note_user_message(s, 'ENTRY #247, decide GO or PASS')
        mt.note_user_message(s, 'CLOSE #246', mid_turn=True)

    p = _roll_prompt(env, during_turn)
    state = p[p.index('=== Mid-task rollover state ==='):]
    assert state.startswith(f'=== Mid-task rollover state ===\n{_INFLIGHT}')
    assert 'finish it) ---\nENTRY #247, decide GO or PASS\n' in state
    assert state.index('ENTRY #247') < state.index('--- Unanswered user messages')
    assert state.count('ENTRY #247') == 1
    assert '--- Latest user message (current direction) ---\nCLOSE #246' in state


def test_turn_prompt_from_the_queue_leaves_the_latest_message_alone(monkeypatch):
    from mc import midturn_rollover as mt
    monkeypatch.setattr(mt, '_git', lambda *a: '(clean)')
    monkeypatch.setattr(mt, 'enabled', lambda: True)
    s = {'task': 'first task'}
    mt.note_user_message(s, 'queued one', mid_turn=True)
    mt.note_user_message(s, 'queued two', mid_turn=True)
    mt.note_turn_complete(s)
    mt.note_turn_prompt(s, 'queued one')
    assert s['_mt_latest_user_msg'] == 'queued two'
    block = mt.build_state_block(s, '.')
    assert 'finish it) ---\nqueued one\n' in block
    mt.note_turn_complete(s)
    assert _INFLIGHT not in mt.build_state_block(s, '.')


def test_first_turn_prompt_is_not_called_historical_after_a_steer(monkeypatch):
    from mc import midturn_rollover as mt
    monkeypatch.setattr(mt, '_git', lambda *a: '(clean)')
    monkeypatch.setattr(mt, 'enabled', lambda: True)
    s = {'task': 'build the thing'}
    mt.note_turn_prompt(s, s['task'])
    only = mt.build_state_block(s, '.')
    assert _INFLIGHT not in only, 'AP40: one-prompt worker stays one copy'
    assert only.count('build the thing') == 1
    mt.note_user_message(s, 'also add a test', mid_turn=True)
    block = mt.build_state_block(s, '.')
    assert 'finish it) ---\nbuild the thing\n' in block
    assert block.count('build the thing') == 1
    assert 'historical' not in block


@pytest.mark.parametrize('command,path', [
    ("cat >> /c/repo/docs/_journal/a-b.md <<'EOF'\nx\nEOF", '/c/repo/docs/_journal/a-b.md'),
    (r'echo x | tee -a "C:\repo\docs\_journal\c.md"', r'C:\repo\docs\_journal\c.md'),
    ('echo x > docs/_journal/d.md', 'docs/_journal/d.md'),
    ('cat docs/_journal/only-read.md', None),
    ('grep x docs/_journal/*.md > /tmp/out.txt', None),
])
def test_shell_writes_to_a_journal_are_carried(command, path):
    from mc import midturn_rollover as mt
    assert mt._journal_path({'command': command}) == path


def test_memory_writes_land_under_tmp_not_the_vendor_home(env):
    """MC-1179 T8-7: a reader run writes the project's memory files. They must
    go to the fixture's throwaway claude home, never the operator's real one
    (4,000+ stray dirs accumulated before this was pinned)."""
    from mc import memory as mc_memory
    root = env['tmp'] / 'vendor_home' / 'projects'
    assert Path(mc_memory.CLAUDE_HOME) == root

    env['CONFIG']['midturn_rollover_enabled'] = False

    def lines():
        yield _assistant('tool1', 250_000, 'm1')
        yield _tool_result('tool1')
        yield _assistant('tool2', 300_000, 'm2')
        yield _tool_result('tool2')

    proc = _Proc()
    session = _session(proc)
    del session['_mt_fresh_floor']
    _run_reader(env, lines, session=session, proc=proc)
    time.sleep(0.2)
    written = list(root.rglob('SESSION_LOG.md'))
    assert written, 'the reader run wrote no memory file; the redirect pins nothing'
    assert all(Path(w).is_relative_to(env['tmp']) for w in written)
