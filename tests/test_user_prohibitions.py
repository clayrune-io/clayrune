"""A "don't" the person typed early survives a context rollover
(mc/user_prohibitions.py), and nothing they did not type is carried.

The route tests drive the real /agent/send, the real roll and the real
`_build_handoff_context` over a transcript file. No model CLI is spawned.
"""
import json
from types import SimpleNamespace

import pytest

from tests.test_caller_attribution import (
    CHAIN, CURL_PID, PEER, PEER_PORT, SERVER_PORT, SESSION_PID, FakePsutil, _conn,
)
from tests.test_double_roll_handoff import (  # noqa: F401  (env is a fixture)
    NEW_SID, OLD_SID, _Proc, _session, _wait, env,
)

SID = 'e01660c51470'
DONT = "Don't push until I've seen it."
ORIGIN = {'Origin': 'http://localhost:5199'}
BROWSER_PID = 7000


@pytest.fixture()
def chat(env, monkeypatch, tmp_path):  # noqa: F811
    """A live chat with a real transcript file and a real agent log."""
    from mc import caller_attribution
    ar = env['ar']
    data = tmp_path / 'data'
    data.mkdir()
    monkeypatch.setattr(ar, 'DATA_DIR', data)

    def rows(_pid='p1', **_kw):      # `env` stubs the reader; read the file again
        path = ar._agent_log_path('p1')
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    monkeypatch.setattr(ar, '_load_agent_log', rows)
    ar._save_agent_log('p1', [{'session_id': SID, 'claude_session_id': OLD_SID}])
    monkeypatch.setattr(ar, '_mark_human_joined', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_observe_habit_cue', lambda *a, **k: None)
    paths = {sid: tmp_path / f'{sid}.jsonl' for sid in (OLD_SID, NEW_SID)}

    def find(_pp, sid):
        return paths[sid] if sid in paths and paths[sid].exists() else None
    monkeypatch.setattr(ar, '_find_transcript_file', find)
    monkeypatch.setattr(ar._agent_runtime.get_runtime('claude'), 'transcript_path', find)
    live = _session(SID, OLD_SID, alive=True, context_tokens=1000)
    live['proc'].pid = SESSION_PID
    env['sessions'][SID] = live

    def caller(pid):
        ps = FakePsutil(conns=[_conn(PEER_PORT, SERVER_PORT, pid)],
                        parents={**CHAIN, BROWSER_PID: [1]})
        monkeypatch.setattr(caller_attribution, '_load_psutil', lambda: ps)
    caller(BROWSER_PID)

    def send(message, headers=ORIGIN, **body):
        r = env['client'].post('/api/project/p1/agent/send', headers=headers,
                               environ_overrides=PEER,
                               json={'session_id': SID, 'message': message, **body})
        assert r.status_code == 200, r.get_data(as_text=True)

    def transcript(sid, *turns):
        paths[sid].write_text('\n'.join(json.dumps(
            {'type': role, 'message': {'role': role, 'content': text}})
            for role, text in turns), encoding='utf-8')

    def roll(message):
        """Send over the threshold; return what the fresh process was given."""
        proc = _Proc(alive=True, pid=SESSION_PID)
        monkeypatch.setattr(ar.subprocess, 'Popen', lambda cmd, **kw: proc)
        live.update(status='idle', context_tokens=250_000)   # the last turn ended
        send(message, typed={'pasted': []})
        assert _wait(lambda: bool(proc.stdin.written)), 'fresh process never got the message'
        content = json.loads(proc.stdin.written[0])['message']['content']
        return content if isinstance(content, str) else ''.join(
            c.get('text', '') for c in content)

    return SimpleNamespace(ar=ar, rows=rows, live=live, send=send, roll=roll,
                           transcript=transcript, caller=caller)


def _long(tag):
    """Turns that alone fill the 8,000 character handoff."""
    return [('user', f'{tag} step {i} ' + 'x' * 3000) for i in range(4)]


def test_early_dont_survives_two_rollovers(chat):
    chat.send(DONT, typed={'pasted': []})
    chat.transcript(OLD_SID, ('user', 'start'), ('user', DONT), *_long('first'))

    first = chat.roll('go on')
    assert 'first step 3' in first and 'first step 0' not in first, 'fixture must drop old turns'
    assert first.count(DONT) == 1
    assert 'A newer message from the user wins' in first

    # The new process now owns the chat, and its own transcript drops turn one.
    chat.live['claude_session_id'] = NEW_SID
    chat.transcript(NEW_SID, ('user', first), *_long('second'))
    second = chat.roll('and on')
    assert 'second step 3' in second and 'second step 0' not in second
    assert second.count(DONT) == 1


def test_line_is_read_back_from_the_log_after_a_restart(chat):
    chat.send(DONT, typed={'pasted': []})
    chat.live.pop('_user_prohibitions', None)
    chat.transcript(OLD_SID, ('user', DONT), *_long('t'))
    assert DONT in chat.roll('go on')


def test_a_line_the_handoff_already_quotes_is_not_repeated(chat):
    chat.send(DONT, typed={'pasted': []})
    chat.transcript(OLD_SID, ('user', DONT), ('assistant', 'ok'))
    out = chat.roll('go on')
    assert out.count(DONT) == 1 and 'A newer message from the user wins' not in out


@pytest.mark.parametrize('case', ['agent', 'script', 'unvouched', 'pasted', 'garbled'])
def test_what_the_person_did_not_type_is_not_kept(chat, case):
    kw = {'typed': {'pasted': []}}
    if case == 'agent':        # an agent's curl that forges both browser marks
        chat.caller(CURL_PID)
    elif case == 'script':
        kw['headers'] = {}
    elif case == 'unvouched':
        kw = {}
    elif case == 'pasted':
        kw = {'typed': {'pasted': [DONT]}}
    else:
        kw = {'typed': {'pasted': 'x'}}
    chat.send(DONT, **kw)
    assert '_user_prohibitions' not in chat.live
    assert [r['session_id'] for r in chat.rows()] == [SID]
    assert 'user_prohibitions' not in chat.rows()[0]


def test_attribution_that_cannot_tell_keeps_nothing(chat, monkeypatch):
    from mc import caller_attribution
    monkeypatch.setattr(caller_attribution, '_load_psutil', lambda: None)
    chat.send(DONT, typed={'pasted': []})
    assert '_user_prohibitions' not in chat.live


def test_incognito_lines_stay_off_disk(chat):
    chat.live['incognito'] = True
    chat.send(DONT, typed={'pasted': []})
    assert chat.live['_user_prohibitions'][0]['text'] == DONT
    assert [r['session_id'] for r in chat.rows()] == [SID]
    assert 'user_prohibitions' not in chat.rows()[0]


def test_typed_lines_rules():
    from mc.user_prohibitions import typed_lines
    vouched = {'pasted': []}
    assert typed_lines('ok\nplease do  not merge\nMUST NOT ship', vouched) == [
        'please do not merge', 'MUST NOT ship']
    assert typed_lines('don\u2019t ship\ndont ship', vouched) == ['don\u2019t ship', 'dont ship']
    assert typed_lines('> never x\n```\nnever y\n```\n[Attachment: C:/never/a.png]', vouched) == []
    assert typed_lines("don't run rm -rf build", {'pasted': ['rm -rf build']}) == [
        "don't run [pasted text]"]
    assert typed_lines("don't merge\nmail: never reply", {'pasted': ['mail: never reply']}) == []
    assert len(typed_lines('never ' + 'x' * 900, vouched)[0]) == 300


def test_section_is_newest_first_and_capped():
    from mc import user_prohibitions as up
    items = [{'at': f'2026-12-18T10:{i:02d}:00', 'text': f'never {i} ' + 'y' * 200}
             for i in range(50)]
    assert len(up.merge(items)) == up.MAX_LINES
    out = up.section(items, [])
    body = out.removeprefix(up.HEAD + '\n').removesuffix('\n' + up.END)
    assert body.splitlines()[0].startswith('- [2026-12-18T10:49] never 49 ')
    assert len(body) <= up.MAX_TOTAL_CHARS
    assert up.strip_section(f'a\n\n{out}\n\nb') == 'a\n\nb'
    assert up.section([], []) == ''
