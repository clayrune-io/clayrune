"""Claude's safeguard moved the chat to another model: the chat says so, the
taken-back half-answer leaves it, and choosing the first model restarts with -r.

Fixtures are hand-cleaned copies of the event SHAPES (stream: Claude Code
2.1.353; transcript: 2.1.299). No text from a real conversation is in them.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_auto_fresh_live_process import CSID, _Proc, _session, _wait, env  # noqa: F401
from tests.test_background_task_wake import _Proc as _StreamProc, ar  # noqa: F401

ROOT = Path(__file__).parent.parent
FIX = ROOT / 'tests' / 'fixtures'
STREAM = (FIX / 'model_refusal_stream.jsonl').read_text(encoding='utf-8').splitlines()
TRANSCRIPT = FIX / 'model_refusal_transcript.jsonl'
FROM, TO = 'claude-opus-5-5', 'claude-opus-4-8'
LINE = ("[Claude's safeguard moved this chat from Opus 5.5 to Opus 4.8 (category: cyber). "
        "Opus 4.8 answers until you choose a model again.]")


def _read(ar, reader, lines, **extra):
    session = {'project_id': 'p-ref', 'session_id': 's-ref', 'status': 'running',
               'mode': 'B' if reader.endswith('_b') else 'A', 'provider': 'claude',
               'log_lines': [], 'task': 't', 'model': FROM,
               'last_output_time': 0.0, 'last_status_change_time': 0.0, **extra}
    proc = _StreamProc(lines, session, [])
    proc.returncode = 0
    session['proc'] = proc
    getattr(ar, reader)(proc, session)
    return session


READERS = pytest.mark.parametrize('reader', ['_read_agent_stream', '_read_agent_stream_b'])


@READERS
def test_notice_shown_and_half_answer_gone(ar, reader):
    s = _read(ar, reader, STREAM)
    assert s['log_lines'].count(LINE) == 1
    assert 'HALF ANSWER' not in s['log_lines']
    assert 'Kept earlier text.' in s['log_lines']
    assert 'Answer from the second model.' in s['log_lines']


@READERS
def test_no_second_model_is_said_once(ar, reader):
    event = json.loads(STREAM[3])
    event.update(subtype='model_refusal_no_fallback', content='', fallback_model=None,
                 retracted_message_uuids=[])
    s = _read(ar, reader, [STREAM[0], json.dumps(event), json.dumps(event), STREAM[5]])
    told = [l for l in s['log_lines'] if 'safeguard' in l]
    assert told == ["[Claude's safeguard stopped Opus 5.5 (category: cyber). No other model "
                    "took over. Rephrase the message, or choose another model.]"]
    assert not s.get('model_fallback')


@READERS
def test_taken_back_question_card_is_not_asked_at_turn_end(ar, reader):
    """The half-answer may hold an mc:question fence; it must not be asked."""
    half = json.loads(STREAM[2])
    half['message']['content'][0]['text'] = (
        '```mc:question\n{"questions":[{"header":"H","question":"SECRET?","options":'
        '[{"label":"a","description":""},{"label":"b","description":""}]}]}\n```')
    s = _read(ar, reader, [STREAM[0], json.dumps(half), *STREAM[3:6]])
    assert s['log_lines'].count(LINE) == 1
    assert not s.get('waiting_for_question')
    assert not any('SECRET?' in l for l in s['log_lines'])


def test_new_process_on_the_first_model_clears_the_state():
    from mc import model_refusal as mr
    s = {'log_lines': [], 'model': FROM}
    for line in STREAM:
        mr.observe(s, json.loads(line))
    assert mr.view(s)['to'] == TO        # the second turn's init still names 4.8
    mr.observe(s, json.loads(STREAM[0]))
    assert mr.view(s) is None


def test_identical_line_of_another_message_stays():
    from mc import model_refusal as mr
    a, b = ' '.join(['same', 'text']), ' '.join(['same', 'text'])
    s = {'log_lines': [a, b]}
    mr.remember(s, {'uuid': 'u1'}, [a], [])
    mr.remember(s, {'uuid': 'u2'}, [b], [])
    assert mr.take_back(s, ['u2']) == 1
    assert s['log_lines'] == ['same text', '']


def test_reloaded_history_has_the_notice():
    from mc import agent_runtime
    msgs = agent_runtime.get_runtime('claude').parse_transcript_file(TRANSCRIPT)
    assert [m['role'] for m in msgs] == ['user', 'notice', 'assistant']
    assert msgs[1]['text'] == LINE


# -- choosing a model --------------------------------------------------------

def _moved(env, monkeypatch, **extra):
    ar = env['ar']
    live = _session('c1a2b3', **extra)
    live.update(model=FROM, pinned_model=FROM)
    live['model_fallback'] = {'from': FROM, 'to': TO, 'category': 'cyber', 'rechosen': False}
    env['sessions']['c1a2b3'] = live
    monkeypatch.setattr(ar, '_session_too_large', lambda pp, sid: (False, 0))
    monkeypatch.setattr(ar, '_respawn_sysprompt_args', lambda *a, **k: ([], None))
    monkeypatch.setattr(ar, '_refuse_duplicate_spawn', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_build_claude_flags',
                        lambda *a, **k: ['--model', k.get('model_override') or ''])
    spawned = []

    def _popen(cmd, **kw):
        spawned.append(cmd)
        return _Proc(alive=True, pid=999999)
    monkeypatch.setattr(ar.subprocess, 'Popen', _popen)
    return live, spawned


def _followup(env):
    r = env['client'].post('/api/project/p1/agent/followup', json={
        'session_id': 'c1a2b3', 'message': 'go on'})
    assert r.status_code == 200, r.get_data(as_text=True)


def test_choosing_the_first_model_again_restarts_with_resume(env, monkeypatch):
    live, spawned = _moved(env, monkeypatch)
    url = next(str(r) for r in env['client'].application.url_map.iter_rules()
               if r.endpoint.endswith('.agent_set_model'))
    url = re.sub(r'<(?:\w+:)?project_id>', 'p1', url)
    url = re.sub(r'<(?:\w+:)?session_id>', 'c1a2b3', url)
    r = env['client'].post(url, json={'model': FROM})
    assert r.status_code == 200, r.get_data(as_text=True)
    old = live['proc']
    _followup(env)
    assert _wait(lambda: bool(spawned)), 'choosing the first model again did nothing'
    assert spawned[0][spawned[0].index('-r') + 1] == CSID
    assert spawned[0][spawned[0].index('--model') + 1] == FROM
    assert old.stdin.written == []


def test_old_pin_alone_does_not_undo_the_move(env, monkeypatch):
    live, spawned = _moved(env, monkeypatch)
    _followup(env)
    assert live['proc'].stdin.written
    assert spawned == []


def test_status_names_the_answering_model(env, monkeypatch):
    _moved(env, monkeypatch)
    body = env['client'].get('/api/project/p1/agent/status').get_json()
    row = next(s for s in body['sessions'] if s['session_id'] == 'c1a2b3')
    assert row['model_fallback']['to'] == TO
    assert row['model_fallback']['to_label'] == 'Opus 4.8'


@pytest.mark.parametrize('reconnect', [False, True], ids=['open-stream', 'reconnect'])
def test_open_chat_is_told_to_drop_the_text(env, monkeypatch, reconnect):
    from mc import model_refusal as mr
    live, _ = _moved(env, monkeypatch, status='running')
    text = 'HALF ANSWER'
    live['log_lines'] = ['> Ron: hi', text]
    mr.remember(live, {'uuid': 'u-half'}, [text], [])
    if reconnect:
        mr.take_back(live, ['u-half'])
    since = 2 if reconnect else 0
    r = env['client'].get(
        f'/api/project/p1/agent/stream?session=c1a2b3&since={since}&log_epoch=0&log_taken_back=0',
        buffered=False)
    got = []
    try:
        for i, chunk in enumerate(r.response):
            chunk = chunk.decode() if isinstance(chunk, bytes) else chunk
            if chunk.startswith('data: '):
                ev = json.loads(chunk[6:].strip())
                got.append(ev)
                if ev.get('text') == text:
                    mr.take_back(live, ['u-half'])
                if ev['type'] == 'taken_back':
                    break
            assert i < 40, got
    finally:
        r.close()
    assert not any(ev['type'] == 'reset' for ev in got)
    assert got[-1] == {'type': 'taken_back', 'texts': [text], 'log_epoch': 0, 'log_taken_back': 1}


# -- the browser side --------------------------------------------------------

@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_browser_blanks_the_last_copy_only():
    src = (ROOT / 'static/js/resume-preview.js').read_text(encoding='utf-8')
    found = re.search(r'^function blankTakenBackLines\(.*?^}', src, re.S | re.M)
    assert found, 'the page has no handler for a taken-back answer'
    js = ("const agentOutputBuffers={s:['x','half','x','half','end']};let n=0;"
          "function _repaintAgentOutput(){n++}\n" + found.group(0) +
          "\nblankTakenBackLines('s',['half','absent']);"
          "console.log(JSON.stringify([agentOutputBuffers.s,n]))")
    out = subprocess.run(['node', '-e', js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [['x', 'half', 'x', '', 'end'], 1]


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
@pytest.mark.parametrize('rechosen, shown, pinned', [(False, 'Opus 4.8', False),
                                                     (True, 'Opus 5.5', True)])
def test_pill_shows_the_model_that_answers(rechosen, shown, pinned):
    """Runs the page's own model control, cut out of its module."""
    src = (ROOT / 'static/js/chat-engine-menu.js').read_text(encoding='utf-8')
    found = [re.search(pattern, src, re.S | re.M) for pattern in (
        r'^const shortModel = .*?;$', r'^const vendorName = .*?;$',
        r'^export function chatModelControl\(.*?^}')]
    assert all(found), 'the model control moved out of chat-engine-menu.js'
    session = {'pinnedModel': FROM, 'modelFallback': {
        'to': TO, 'from_label': 'Opus 5.5', 'to_label': 'Opus 4.8', 'rechosen': rechosen}}
    js = ("const esc=String;const window={jsAttr:String,_modelShortLabel:"
          "i=>({'claude-opus-5-5':'Opus 5.5'}[i]||i)};const providersKnown=()=>[];"
          + '\n'.join(m.group(0) for m in found if m).replace('export function', 'function')
          + f"\nconsole.log(chatModelControl({json.dumps(session)},'s','p',"
          f"{{provider:'claude',model:'{FROM}',title:'T',suffix:''}}))")
    out = subprocess.run(['node', '-e', js], capture_output=True, text=True,
                         encoding='utf-8', timeout=30)
    assert out.returncode == 0, out.stderr
    assert f'<span class="cms-val">{shown}</span>' in out.stdout
    assert ('cms-pin' in out.stdout) is pinned
