"""MC-1150: the Claude Mode B reader survives a server restart.

This is condition (b) for 'claude:B' in `agent_shim_adopt.RESTORABLE_READER_PATHS`.
A stand-in server (tests/claude_b_survive_standin.py) runs one scripted Mode B
CLI (tests/fake_claude_b_script.py) under a real shim through the production
`spawn_engine_proc`, `_read_agent_stream_b` and checkpointer. It is really
killed in the middle; a second process then runs the boot phases of server.py
(`claim_all`, `start_all`, `replay_pending`) with the production registry.

Each case also runs the same script with NO restart and compares what the chat
holds at the end, field by field: the restarted chat must end where the
uninterrupted one does, with every line once and one finished completion.

Process hygiene: every server, shim and CLI started here is killed at teardown
by (pid, create-time); the dying server is killed by its recorded pid.

Run:  .venv/Scripts/python.exe -m pytest tests/test_reader_state_b_restart.py -q
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from mc import agent_shim_adopt as A  # noqa: E402
from mc import agent_shim_client as C  # noqa: E402

from tests.test_agent_shim import Tracker, wait_for  # noqa: E402
from tests.test_agent_spawn import _kill_server  # noqa: E402

STANDIN = str(REPO / 'tests' / 'claude_b_survive_standin.py')
SID = 'b_survive'
CC_SID = '11111111-2222-3333-4444-555555555555'
SAME = ('status', 'lines', 'pending_questions', 'waiting_for_question', 'num_turns',
        'cost_usd', 'claude_session_id', 'tool_id_name', 'process_alive')

INIT = {'line': {'type': 'system', 'subtype': 'init', 'session_id': CC_SID, 'cwd': '.',
                 'model': 'claude-haiku-4-5', 'tools': ['Bash']}}


def _say(text):
    return {'line': {'type': 'assistant', 'session_id': CC_SID,
                     'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}}


def _tool(tool_id, command):
    return {'line': {'type': 'assistant', 'session_id': CC_SID, 'message': {
        'role': 'assistant',
        'content': [{'type': 'tool_use', 'id': tool_id, 'name': 'Bash', 'input': {'command': command}}]}}}


def _tool_result(tool_id, text):
    return {'line': {'type': 'user', 'session_id': CC_SID, 'message': {
        'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': tool_id, 'content': text}]}}}


def _result(text, cost=0.0123):
    return {'line': {'type': 'result', 'subtype': 'success', 'is_error': False, 'num_turns': 3,
                     'total_cost_usd': cost, 'session_id': CC_SID, 'result': text,
                     'usage': {'input_tokens': 10, 'output_tokens': 5}}}


GO = {'wait_go': True}
QUESTION = ('I need one answer before I go on.\n```mc:question\n' + json.dumps({'questions': [{
    'header': 'Colour', 'question': 'Which colour?', 'multiSelect': False,
    'options': [{'label': 'Red', 'description': 'the warm one'},
                {'label': 'Blue', 'description': 'the cool one'}]}]}) + '\n```')


@pytest.fixture
def tracker():
    t = Tracker()
    yield t
    t.reap()


def _json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() and path.stat().st_size else None
    except (ValueError, OSError):       # half written, or being replaced right now
        return None


def _script(work, steps):
    work.mkdir(parents=True, exist_ok=True)
    path = work / 'script.json'
    path.write_text(json.dumps(steps), encoding='utf-8')
    return str(path)


def _start(work, tracker, steps, crash_point=''):
    args = [sys.executable, STANDIN, 'start', str(work), SID, _script(work, steps)]
    if crash_point:
        args.append(crash_point)
    srv = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rec = wait_for(lambda: _json(work / 'start.json'), timeout=60)
    if not rec:
        srv.kill()
    assert rec and rec.get('shim_proc') is True, rec
    assert wait_for(lambda: _json(C.session_dir(work / 'shims', SID) / 'shim.json'), 15)
    tracker.add_manifest(C.session_dir(work / 'shims', SID))
    return srv, rec


def _finish(args, report, timeout=120):
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        raise
    rep = _json(report)
    assert rep is not None, f'{args[2]} server wrote no report (rc={p.returncode}):\n{out[-3000:]}'
    return rep


def _adopt(work, wait):
    return _finish([sys.executable, STANDIN, 'adopt', str(work), SID, wait], work / 'adopt.json')


def _control(work, tracker, steps, wait):
    """The same script read by one server that is never restarted."""
    (work / 'go').parent.mkdir(parents=True, exist_ok=True)
    script = _script(work, steps)
    (work / 'go').write_text('go', encoding='utf-8')
    p = subprocess.Popen([sys.executable, STANDIN, 'control', str(work), SID, script, wait],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def done():
        try:
            out, _ = p.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            p.kill()
            raise
        tracker.add_manifest(C.session_dir(work / 'shims', SID))
        rep = _json(work / 'control.json')
        assert rep is not None, f'control server wrote no report (rc={p.returncode}):\n{out[-3000:]}'
        return rep
    return done


def _rows(work):
    f = work / 'completions.log'
    return [r.split()[0] for r in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []


def _live(work):
    return (_json(work / 'live.json') or {}).get('lines') or []


def _kill(srv, rec):
    _kill_server(rec['pid'])                        # what a restart does to the server
    srv.kill()
    srv.wait(10)


def _restart_mid_turn(tmp_path, tracker, steps, wait, *, cut_when, after_kill=None):
    """Run `steps` twice: once killed when `cut_when(lines)` holds and adopted
    by a second server, once uninterrupted. Returns (adopted, control, rows)."""
    work, ctl = tmp_path / 'restart', tmp_path / 'control'
    control = _control(ctl, tracker, steps, wait)
    srv, rec = _start(work, tracker, steps)
    sdir = C.session_dir(work / 'shims', SID)
    try:
        assert wait_for(lambda: cut_when(_live(work)), 30), _live(work)
        # A checkpoint at or past the cut: the adopted reader starts there.
        assert wait_for(lambda: (A.read_checkpoint(sdir) or {}).get('consumed_offset'), 15)
        _kill(srv, rec)
        assert not any(r in ('turn', 'exit') for r in _rows(work)), 'the turn ended before the restart'
        if after_kill:
            after_kill(work, sdir)
        (work / 'go').write_text('go', encoding='utf-8')
        rep = _adopt(work, wait)
    finally:
        if srv.poll() is None:
            srv.kill()
    assert rep['claimed'] == [SID] and rep['started'] == [SID], rep
    assert rep['adopted'] is True
    assert rep['checkpoint_reader'] and rep['checkpoint_reader']['started'] is True, rep
    return rep, control(), rep['rows']


def _same_as_control(rep, ctl):
    for field in SAME:
        assert rep[field] == ctl[field], f'{field} differs after a restart:\n{rep[field]}\n-- uninterrupted:\n{ctl[field]}'


def test_claude_b_is_restorable_in_production():
    assert 'claude:B' in A.RESTORABLE_READER_PATHS
    assert A.reader_path_restorable('claude', 'B')


def test_restart_while_output_is_still_arriving(tmp_path, tracker):
    said = [f'Line {n} of the reply.' for n in range(30)]
    steps = [INIT] + [x for text in said for x in (_say(text), {'sleep': 0.12})] + [_result(said[-1])]
    rep, ctl, rows = _restart_mid_turn(
        tmp_path, tracker, steps, 'idle', cut_when=lambda lines: any('Line 4 ' in x for x in lines))
    assert rep['status'] == 'idle' and rep['process_alive'] is True, rep
    for text in said:
        assert rep['lines'].count(text) == 1, f'{text!r} is in the chat {rep["lines"].count(text)} times'
    assert rows == ['turn'], f'the turn must complete exactly once, got {rows}'
    assert rep['num_turns'] == 3 and rep['claude_session_id'] == CC_SID
    _same_as_control(rep, ctl)


def test_restart_when_the_cli_reaches_the_end_of_its_output_in_the_gap(tmp_path, tracker):
    steps = [INIT, _say('Working on it.'), GO, _say('All done, here is the answer.'),
             _result('All done, here is the answer.'), {'sleep': 0.2}, {'exit': 0}]

    def cli_ends_in_the_gap(work, sdir):
        (work / 'go').write_text('go', encoding='utf-8')
        assert wait_for(lambda: (sdir / 'exit.json').exists(), 30), 'CLI never finished in the gap'

    rep, ctl, rows = _restart_mid_turn(
        tmp_path, tracker, steps, 'completed', after_kill=cli_ends_in_the_gap,
        cut_when=lambda lines: 'Working on it.' in lines)
    assert rep['status'] == 'completed' and rep['process_alive'] is False, rep
    assert rep['lines'].count('All done, here is the answer.') == 1, rep['lines']
    assert rows.count('turn') == 1, f'the turn must complete exactly once, got {rows}'
    assert rows == ctl['rows'], 'the restart changed which completions ran'
    _same_as_control(rep, ctl)


def test_restart_in_the_middle_of_a_half_read_question_block(tmp_path, tracker):
    # The question is read (and held for the turn boundary) before the restart;
    # the `result` that turns it into a form arrives after.
    steps = [INIT, _say(QUESTION), GO, _result('asked')]
    rep, ctl, rows = _restart_mid_turn(
        tmp_path, tracker, steps, 'question',
        cut_when=lambda lines: any('I need one answer' in x for x in lines))
    assert rep['waiting_for_question'] is True, rep
    assert [q['questions'][0]['question'] for q in rep['pending_questions']] == ['Which colour?'], rep
    assert not any('mc:question' in x for x in rep['lines']), 'the raw block reached the chat'
    assert rows.count('turn') <= 1, rows
    assert rows == ctl['rows'], 'the restart changed which completions ran'
    _same_as_control(rep, ctl)


def test_restart_during_a_tool_call(tmp_path, tracker):
    steps = [INIT, _say('Running the command now.'), _tool('toolu_01', 'sleep 5 && echo done'), GO,
             _tool_result('toolu_01', 'done'), _say('The command printed done.'),
             _result('The command printed done.')]
    rep, ctl, rows = _restart_mid_turn(
        tmp_path, tracker, steps, 'idle', cut_when=lambda lines: any('sleep 5' in x for x in lines))
    assert rep['status'] == 'idle', rep
    assert rep['tool_id_name'] == {'toolu_01': 'Bash'}, 'the open tool call was not carried'
    assert sum('sleep 5' in x for x in rep['lines']) == 1, rep['lines']
    assert rep['lines'].count('The command printed done.') == 1, rep['lines']
    assert rows == ['turn'], f'the turn must complete exactly once, got {rows}'
    _same_as_control(rep, ctl)


@pytest.mark.parametrize('crash_point', ['before_complete', 'mid_complete', 'after_complete'])
def test_restart_straight_after_the_final_result_line(tmp_path, tracker, crash_point):
    """The server dies at each boundary of the turn completion. However far it
    got, the turn is completed once: by the server that died, by the replay of
    the completion it began, or by the adopted reader reading the result."""
    work = tmp_path / 'restart'
    steps = [INIT, _say('Here is the whole answer.'), _result('Here is the whole answer.')]
    srv = _start(work, tracker, steps, crash_point)[0]
    try:
        assert srv.wait(60) == 0, 'the stand-in server did not end itself at the crash point'
        rep = _adopt(work, 'idle')
    finally:
        if srv.poll() is None:
            srv.kill()
    rows = rep['rows']
    done = [r for r in rows if r in ('turn', 'replay-turn')]
    assert len(done) == 1, f'{crash_point}: the turn must complete exactly once, got {rows}'
    assert done == {'before_complete': ['turn'], 'mid_complete': ['replay-turn'],
                    'after_complete': ['turn']}[crash_point], rows
    if rep['adopted']:
        assert rep['lines'].count('Here is the whole answer.') == 1, rep['lines']
        assert rep['status'] == 'idle' and rep['num_turns'] == 3, rep
