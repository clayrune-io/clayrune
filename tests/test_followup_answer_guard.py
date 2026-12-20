"""Answer-in-place (D3): the optional `expect` guard on /agent/followup.

The overview sends `expect`; the chat form and the emailed-question relay do
not, and must behave exactly as before. Real route via the Flask client (same
fixture shape as test_one_process_per_conversation.py), fake live process.
"""
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import answer_guard as ag  # noqa: E402
from mc import pending_view as pv  # noqa: E402

CSID = '3f6c790f-9ec2-4ded-9793-970a6a2f340b'
URL = '/api/project/p1/agent/followup'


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
    def __init__(self, alive=True, pid=424242):
        self.alive = alive
        self.pid = pid
        self.stdin = _Stdin()

    def poll(self):
        return None if self.alive else 0


def _session(sid, csid=CSID, **kw):
    s = {
        'session_id': sid, 'project_id': 'p1', 'claude_session_id': csid,
        'status': 'idle', 'task': 'chat', 'log_lines': ['> Ron: hi', 'hello'],
        'started_at': '2026-09-14T20:00:00Z', 'mode': 'B', 'proc': _Proc(),
        'process_alive': True, 'stdin_lock': threading.Lock(),
        'last_output_time': 0.0, 'last_status_change_time': 0.0,
    }
    s.update(kw)
    return s


def _asking(qid='q1', **kw):
    return _session('a', waiting_for_question=True,
                    pending_questions=[{'question_id': qid, 'questions': [
                        {'question': 'Which?', 'options': [{'label': 'x'}]}]}], **kw)


def _plan_session(text='1. a', **kw):
    d = Path(tempfile.mkdtemp(prefix='aip_plan_'))
    f = d / 'plan.md'
    f.write_text(text, encoding='utf-8')
    return _session('a', waiting_for_plan_approval=True, plan_file=str(f), **kw)


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint)
    from mc import state as mc_state
    from mc.blueprints import agent_routes as ar
    from mc.delegation_delivery import DeliveryStore
    from mc.blueprints import local_auth as la

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    project_path = tmp_path / 'proj'
    project_path.mkdir()
    project = {'id': 'p1', 'project_path': str(project_path), 'provider': 'claude'}
    monkeypatch.setattr(ar, 'load_project', lambda pid: project)
    monkeypatch.setattr(ar, '_delivery_store', DeliveryStore(tmp_path / 'delegation.db'))
    monkeypatch.setattr(ar, '_load_agent_log', lambda pid, **k: [])
    monkeypatch.setattr(ar, '_log_agent_activity', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_pid_is_alive', lambda pid: True)
    monkeypatch.setattr(ar._memory_turn, 'refresh_for_turn', lambda *a, **k: {'block': ''})
    monkeypatch.setattr(ar._behavior_tail, 'render', lambda *a, **k: '')
    monkeypatch.setitem(mc_state.CONFIG, 'sticky_agent_settings', False)
    monkeypatch.setitem(mc_state.CONFIG, 'auto_model_enabled', False)

    def _no(what):
        def _f(*a, **k):
            raise AssertionError(f'{what} must not run')
        return _f
    monkeypatch.setattr(ar.subprocess, 'Popen', _no('subprocess.Popen'))

    snapshot = dict(mc_state.agent_sessions)
    mc_state.agent_sessions.clear()
    server.app.config['TESTING'] = True
    try:
        yield {'client': server.app.test_client(), 'ar': ar,
               'sessions': mc_state.agent_sessions, 'mp': monkeypatch, 'no': _no}
    finally:
        mc_state.agent_sessions.clear()
        mc_state.agent_sessions.update(snapshot)


def _post(env, sid='a', message='the answer', **extra):
    return env['client'].post(URL, json={'session_id': sid, 'message': message, **extra})


# ── pure helper ─────────────────────────────────────────────────────────────

def test_parse_accepts_only_the_two_shapes():
    assert ag.parse({'kind': 'plan', 'plan_id': ' p1 '}) == {'kind': 'plan', 'plan_id': 'p1'}
    assert ag.parse({'kind': 'question', 'question_id': ' q ', 'x': 1}) == {'kind': 'question', 'question_id': 'q'}
    for bad in (None, 'plan', [], {}, {'kind': 'plan'}, {'kind': 'plan', 'plan_id': ''}, {'kind': 'question'}, {'kind': 'question', 'question_id': ''},
                {'kind': 'question', 'question_id': 5}, {'kind': 'other'}):
        assert ag.parse(bad) is None


def test_check_question_and_plan():
    q = {'kind': 'question', 'question_id': 'q1'}
    assert ag.check(_asking('q1'), q) is None
    assert ag.check(_asking('other'), q)
    assert ag.check(_session('a'), q)
    assert ag.check(_session('a', pending_questions=_asking()['pending_questions']), q)  # flag cleared
    assert ag.check(None, q)
    plan = _plan_session()
    assert ag.check(plan, {'kind': 'plan', 'plan_id': pv.plan_id_of_text('1. a')}) is None
    assert ag.check(plan, {'kind': 'plan', 'plan_id': 'other'})          # a different plan
    assert ag.check(_session('a'), {'kind': 'plan', 'plan_id': pv.plan_id_of_text('1. a')})


# ── with expect ─────────────────────────────────────────────────────────────

def test_matching_question_expect_is_delivered_and_gates_cleared(env):
    sess = _asking('q1')
    env['sessions']['a'] = sess
    resp = _post(env, expect={'kind': 'question', 'question_id': 'q1'})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _wait(lambda: sess['proc'].stdin.written)
    assert 'the answer' in sess['proc'].stdin.written[0]
    assert not sess['waiting_for_question'] and 'pending_questions' not in sess


def test_matching_plan_expect_is_delivered(env):
    sess = _plan_session()
    env['sessions']['a'] = sess
    resp = _post(env, message='Plan approved, please continue.',
                 expect={'kind': 'plan', 'plan_id': pv.plan_id_of_text('1. a')})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _wait(lambda: sess['proc'].stdin.written)
    assert sess['waiting_for_plan_approval'] is False


@pytest.mark.parametrize('expect,sess_kw', [
    ({'kind': 'question', 'question_id': 'gone'}, {}),                       # wrong qid
    ({'kind': 'question', 'question_id': 'q1'}, {'waiting_for_question': False}),
    ({'kind': 'plan', 'plan_id': 'x'}, {}),                                             # not waiting for a plan
])
def test_stale_expect_is_409_and_nothing_happens(env, expect, sess_kw):
    sess = _asking('q1')
    sess.update(sess_kw)
    env['sessions']['a'] = sess
    before_pending = list(sess.get('pending_questions', []))
    before_log = list(sess['log_lines'])
    before_flags = (sess.get('waiting_for_question'), sess.get('waiting_for_plan_approval'))

    resp = _post(env, expect=expect)

    assert resp.status_code == 409
    assert resp.get_json()['stale'] is True and resp.get_json()['ok'] is False
    time.sleep(0.2)
    assert sess['proc'].stdin.written == []
    assert sess['log_lines'] == before_log
    assert sess.get('pending_questions', []) == before_pending
    assert (sess.get('waiting_for_question'), sess.get('waiting_for_plan_approval')) == before_flags


def test_expect_with_a_session_not_in_memory_is_409_and_never_revives(env):
    ar = env['ar']
    env['mp'].setattr(ar, '_revive_from_agent_log', env['no']('revive'))
    env['mp'].setattr(ar, '_dispatch_agent_internal', env['no']('dispatch'))
    resp = _post(env, sid='ghost', expect={'kind': 'question', 'question_id': 'q1'})
    assert resp.status_code == 409 and resp.get_json()['stale'] is True


def test_expect_on_another_projects_session_is_stale(env):
    sess = _asking('q1')
    sess['project_id'] = 'other'
    env['sessions']['a'] = sess
    resp = _post(env, expect={'kind': 'question', 'question_id': 'q1'})
    assert resp.status_code == 409
    assert 'pending_questions' in sess


def test_malformed_expect_is_400(env):
    env['sessions']['a'] = _asking('q1')
    for bad in ('question', {'kind': 'question'}, {'kind': 'x'}, None):
        assert _post(env, expect=bad).status_code == 400


def test_two_sequential_expect_posts_deliver_exactly_once(env):
    sess = _asking('q1')
    env['sessions']['a'] = sess
    exp = {'kind': 'question', 'question_id': 'q1'}
    first = _post(env, message='first', expect=exp)
    second = _post(env, message='second', expect=exp)
    assert (first.status_code, second.status_code) == (200, 409)
    assert _wait(lambda: sess['proc'].stdin.written)
    time.sleep(0.2)
    assert len(sess['proc'].stdin.written) == 1 and 'first' in sess['proc'].stdin.written[0]


def test_expect_validation_errors_come_after_the_existing_400s(env):
    assert _post(env, message='', expect={'kind': 'plan', 'plan_id': 'x'}).status_code == 400
    r = env['client'].post(URL, json={'message': 'hi', 'expect': {'kind': 'plan', 'plan_id': 'x'}})
    assert r.status_code == 400


# ── without expect: chat and email are unchanged ────────────────────────────

def test_no_expect_is_never_guarded_even_when_nothing_is_pending(env):
    """Chat/email behaviour today: a followup to a session that is not waiting
    is just delivered. The guard must not creep onto that path."""
    sess = _session('a')
    env['sessions']['a'] = sess
    resp = _post(env)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _wait(lambda: sess['proc'].stdin.written)
    assert 'the answer' in sess['proc'].stdin.written[0]


def test_no_expect_still_clears_gates_and_delivers_a_stale_qid(env):
    sess = _asking('q1')
    env['sessions']['a'] = sess
    resp = _post(env)
    assert resp.status_code == 200
    assert _wait(lambda: sess['proc'].stdin.written)
    assert not sess['waiting_for_question'] and 'pending_questions' not in sess


def _normalise(written):
    # The clock line is wall-time; everything else must match byte for byte.
    return re.sub(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?\S*|\b\d{1,2}:\d{2}(:\d{2})?\b', '<t>', ''.join(written))


def test_bytes_written_to_the_agent_are_identical_with_and_without_expect(env):
    """`expect` is a gate, not a payload: the agent sees the same bytes either way."""
    plain, guarded = _asking('q1'), _asking('q1')
    env['sessions']['a'] = plain
    msg = 'I answered your AskUserQuestion.\n\nQ: Which?\nA: x'
    assert _post(env, message=msg).status_code == 200
    assert _wait(lambda: plain['proc'].stdin.written)
    env['sessions'].clear()
    env['sessions']['a'] = guarded
    assert _post(env, message=msg, expect={'kind': 'question', 'question_id': 'q1'}).status_code == 200
    assert _wait(lambda: guarded['proc'].stdin.written)
    assert _normalise(plain['proc'].stdin.written) == _normalise(guarded['proc'].stdin.written)
    assert msg in ''.join(plain['proc'].stdin.written).replace('\\n', '\n')


# ── review fixes: plan identity, revival, side-effect ordering ──────────────

def test_a_revised_plan_cannot_be_approved_with_the_old_plan_id(env):
    """The card showed plan v1; the agent has since written v2. Approving with
    v1's id must be refused and nothing delivered."""
    sess = _plan_session('1. old')
    env['sessions']['a'] = sess
    shown = pv.plan_id_of_text('1. old')
    Path(sess['plan_file']).write_text('1. new and different', encoding='utf-8')
    resp = _post(env, message='Plan approved, please continue.', expect={'kind': 'plan', 'plan_id': shown})
    assert resp.status_code == 409 and resp.get_json()['stale'] is True
    time.sleep(0.2)
    assert sess['proc'].stdin.written == [] and sess['waiting_for_plan_approval'] is True


def test_plan_without_a_plan_id_is_400(env):
    env['sessions']['a'] = _plan_session()
    assert _post(env, expect={'kind': 'plan'}).status_code == 400


def test_plan_file_endpoint_id_matches_the_pending_view(env):
    """The id the UI gets with the text is the id the guard checks."""
    sess = _plan_session('1. a\n2. b')
    env['sessions']['a'] = sess
    env['mp'].setattr(env['ar'], '_is_plan_path', lambda p: True)   # tmp dir is outside the plans dir
    r = env['client'].get('/api/project/p1/agent/plan-file?session=a')
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['plan_id'] == pv.view(sess)['plan_id']


def test_session_vanishing_after_the_early_check_never_revives(env):
    """The early check passes, then the session is purged before the revival
    pre-check: still 409, and _revive_from_agent_log is never reached."""
    ar = env['ar']
    env['mp'].setattr(ar, '_revive_from_agent_log', env['no']('revive'))
    env['mp'].setattr(ar, '_dispatch_agent_internal', env['no']('dispatch'))
    env['mp'].setattr(ar._answer_guard, 'check', lambda *a, **k: None)
    resp = _post(env, sid='ghost', expect={'kind': 'question', 'question_id': 'q1'})
    assert resp.status_code == 409 and resp.get_json()['stale'] is True


def _spy_side_effects(env):
    calls = []
    ar = env['ar']
    env['mp'].setattr(ar, '_mark_human_joined', lambda *a, **k: calls.append('joined'))
    env['mp'].setattr(ar, '_observe_habit_cue', lambda *a, **k: calls.append('cue'))
    return calls


def test_stale_expect_runs_no_human_side_effects(env):
    calls = _spy_side_effects(env)
    env['sessions']['a'] = _asking('q1')
    assert _post(env, expect={'kind': 'question', 'question_id': 'gone'}).status_code == 409
    assert calls == []


def test_lost_locked_recheck_runs_no_human_side_effects(env):
    """Early check passes, the locked re-check (right before clear_gates) fails."""
    calls = _spy_side_effects(env)
    sess = _asking('q1')
    env['sessions']['a'] = sess
    n = {'i': 0}

    def flaky(session, expect):
        n['i'] += 1
        return None if n['i'] == 1 else 'lost the race'
    env['mp'].setattr(env['ar']._answer_guard, 'check', flaky)
    assert _post(env, expect={'kind': 'question', 'question_id': 'q1'}).status_code == 409
    assert n['i'] == 2 and calls == []
    assert sess['waiting_for_question'] is True


def test_successful_expect_and_plain_followups_still_run_side_effects(env):
    calls = _spy_side_effects(env)
    env['sessions']['a'] = _asking('q1')
    assert _post(env, expect={'kind': 'question', 'question_id': 'q1'}).status_code == 200
    assert sorted(calls) == ['cue', 'joined']
    calls.clear()
    env['sessions']['a'] = _session('a')
    assert _post(env).status_code == 200
    assert sorted(calls) == ['cue', 'joined']
