"""A turn that waits on a hook, or on its own running tool, is alive.

Claude Code sends `tool_progress` (tool_use_id 'hook-...') every 30 s while a
turn waits on a hook. Every Claude stream reader must stamp last_output_time on
it, or the Guardian ends the chat as hung once it is silent and CPU-idle.

The same line comes for a running tool ('toolu_...'), and it counts too, as does
the tool's result. It did not at first: 6f47f204 was only about hooks and left
real tools as they were. On 2026-12-21 the Guardian then ended a chat that was
waiting for its own shell commands, 1234 s after the last line it counted.
"""
import importlib
import io
import json

import pytest

import mc.agent_runtime as art
from mc.agent_runtime import SessionHandle

HOOK_LINE = json.dumps({
    'type': 'tool_progress', 'tool_use_id': 'hook-abc123', 'tool_name': 'Stop',
    'parent_tool_use_id': None, 'elapsed_time_seconds': 30,
    'session_id': '11111111-2222-3333-4444-555555555555'})
TOOL_LINE = json.dumps({
    'type': 'tool_progress', 'tool_use_id': 'toolu_01', 'tool_name': 'Bash',
    'elapsed_time_seconds': 30})


def _tool_line(elapsed):
    return json.dumps({**json.loads(TOOL_LINE), 'heartbeat': True, 'elapsed_time_seconds': elapsed})


RESULT_LINE = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
    {'type': 'tool_result', 'tool_use_id': 'toolu_01', 'content': 'done'}]}})
PROMPT_LINE = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
    {'type': 'text', 'text': 'hello'}]}})


def test_parse_event_recognises_hook_progress_only():
    rt = art.ClaudeRuntime()
    ev = rt.parse_event(HOOK_LINE, 'mc1')
    assert ev is not None and ev.type == art.EventType.HOOK_PROGRESS
    assert ev.payload['hook_event'] == 'Stop'
    assert ev.payload['text'] == '[Waiting on hook: Stop]'
    assert rt.parse_event(TOOL_LINE, 'mc1') is None  # note_tool_progress stamps it, no chat line


def test_note_hook_progress_stamps_and_dedupes():
    rt = art.ClaudeRuntime()
    s = {'log_lines': [], 'last_output_time': 0.0}
    shown = []
    for now in (0, 30, 60, 300, 330):
        n = len(s['log_lines'])
        art.note_hook_progress(s, rt.parse_event(HOOK_LINE), now=now)
        shown.append(len(s['log_lines']) > n)
        assert s['last_output_time'] == now
    assert shown == [True, False, False, True, False]
    # a different hook event is a new wait
    other = json.loads(HOOK_LINE)
    other['tool_name'] = 'PreToolUse'
    art.note_hook_progress(s, rt.parse_event(json.dumps(other)), now=331)
    assert s['log_lines'][-1] == '[Waiting on hook: PreToolUse]'


class _FakeProc:
    def __init__(self, lines):
        self.stdout = io.StringIO('\n'.join(lines) + '\n')
        self.pid = -1

    def wait(self):
        return 0

    def kill(self):
        pass


def _session():
    return {'project_id': 'p-hook', 'session_id': 'mc-hook', 'status': 'running',
            'log_lines': [], 'last_output_time': 0.0, 'last_status_change_time': 0.0,
            'provider': 'claude'}


@pytest.mark.parametrize('reader', ['_read_agent_stream', '_read_agent_stream_b'])
def test_routes_readers_stamp_on_hook_progress(tmp_data_dir, reader):
    server = importlib.import_module('server')
    importlib.reload(server)
    session = _session()
    proc = _FakeProc([HOOK_LINE, HOOK_LINE])
    session['proc'] = proc
    getattr(server, reader)(proc, session)
    assert session['last_output_time'] > 0.0
    assert session['log_lines'] == ['[Waiting on hook: Stop]']
    assert not any('{' in ln for ln in session['log_lines'])


@pytest.mark.parametrize('reader', ['_read_agent_stream', '_read_agent_stream_b'])
@pytest.mark.parametrize('line, counts', [
    (TOOL_LINE, True), (RESULT_LINE, True),
    (_tool_line(1800), True), (_tool_line(1830), False),
    (_tool_line(None), False), (_tool_line('30'), False),
    (PROMPT_LINE, False),
], ids=['heartbeat', 'result', 'at-the-limit', 'past-the-limit', 'no-time', 'odd-time', 'plain-user-line'])
def test_routes_readers_stamp_while_a_tool_runs(tmp_data_dir, reader, line, counts):
    server = importlib.import_module('server')
    importlib.reload(server)
    session = _session()
    proc = _FakeProc([line])
    session['proc'] = proc
    getattr(server, reader)(proc, session)
    assert (session['last_output_time'] > 0.0) is counts
    assert not any('{' in ln for ln in session['log_lines'])


@pytest.mark.parametrize('line, counts', [(TOOL_LINE, True), (_tool_line(1830), False)])
def test_generic_mode_a_reader_stamps_while_a_tool_runs(line, counts):
    proc = _FakeProc([line])
    session = {'log_lines': [], 'proc': proc, 'last_output_time': 0.0}
    handle = SessionHandle(
        mc_session_id='sid-1', provider='claude', mode='A', project_path='/p',
        project_id='proj1', session_dict=session, meta={'callbacks': {}})
    art._mode_a_reader(proc, handle, art.ClaudeRuntime())
    assert (session['last_output_time'] > 0.0) is counts
    assert not any('{' in str(ln) for ln in session['log_lines'])


def test_generic_mode_a_reader_stamps_on_hook_progress():
    proc = _FakeProc([HOOK_LINE])
    session = {'log_lines': [], 'proc': proc, 'last_output_time': 0.0}
    handle = SessionHandle(
        mc_session_id='sid-1', provider='claude', mode='A', project_path='/p',
        project_id='proj1', session_dict=session, meta={'callbacks': {}})
    art._mode_a_reader(proc, handle, art.ClaudeRuntime())
    assert session['last_output_time'] > 0.0
    assert '[Waiting on hook: Stop]' in session['log_lines']
    assert not any('{' in str(ln) for ln in session['log_lines'])


def test_guardian_spares_a_session_waiting_on_a_hook(monkeypatch):
    from mc.blueprints import agent_routes as routes
    killed = []
    monkeypatch.setattr(routes, '_proc_is_cpu_idle', lambda *a: True)
    monkeypatch.setattr(routes, '_pid_is_alive', lambda pid: True)
    monkeypatch.setattr(routes, '_kill_proc_background', killed.append)

    class _Alive:
        pid = 424242

        def poll(self):
            return None

    now = routes._time.time()
    s = {'project_id': 'p-hook', 'session_id': 'mc-hook', 'status': 'running',
         'mode': 'B', 'proc': _Alive(), 'provider': 'claude', 'log_lines': [],
         'last_output_time': now - 3600, 'last_status_change_time': now - 3600}
    routes._note_hook_progress(s, HOOK_LINE)
    routes._guardian_check_session('mc-hook', s, routes._time.time() + 30)
    assert killed == [] and 'guardian_state' not in s
