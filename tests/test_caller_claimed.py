"""A chat's command whose parent chain is broken is not taken for a person.

Under Git Bash a program behind `timeout` or `env` has a parent that has already
ended. `mc.caller_attribution.request_attribution` then reads the session id in
the caller's environment and answers CLAIMED. A claim only takes away: every
gate that refuses an agent refuses it too, and nothing that asks for ATTRIBUTED
is given on it. Only the OS process table is faked, except in the last test.
"""
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mc import caller_attribution as ca, state, unattended  # noqa: E402
from tests.test_agent_routes import client  # noqa: E402,F401
from tests.test_agent_send_caller_attribution import rig  # noqa: E402,F401
from tests.test_caller_attribution import (  # noqa: E402,F401
    CHAIN, CURL_PID, OWN_PID, PEER, PEER_PORT, SERVER_PORT, SESSION_PID,
    FakePsutil, _conn, _isolated_process_tracker, _stub_dispatch,
)

ORIGIN = {'Origin': 'http://localhost:5199'}
PAGE = {**ORIGIN, 'Sec-Fetch-Site': 'same-origin'}
LOST_PID = 7000          # its parent has ended
ENV = {'CLAYRUNE_SESSION_ID': 'sess-1'}


def _psutil(pid=LOST_PID, env=None, parents=None):
    ps = FakePsutil(conns=[_conn(PEER_PORT, SERVER_PORT, pid)],
                    parents=parents or {LOST_PID: [], **CHAIN})

    def environ(self):
        if isinstance(env, Exception):
            raise env
        return dict(env or {})
    ps.Process.environ = environ
    return ps


@pytest.fixture()
def call(monkeypatch):
    """call(env=..., pid=...): who the next requests come from. One live manual chat."""
    monkeypatch.setitem(state.agent_sessions, 'sess-1', {
        'proc': SimpleNamespace(pid=SESSION_PID, poll=lambda: None), 'session_id': 'sess-1',
        'project_id': 'p1', 'trigger_type': 'manual', 'status': 'running'})
    monkeypatch.setattr(ca.os, 'getpid', lambda: OWN_PID)

    def use(env=ENV, **kw):
        monkeypatch.setattr(ca, '_load_psutil', lambda: _psutil(env=env, **kw))
    use()
    return use


@pytest.fixture()
def ctx():
    app = Flask(__name__)

    def make(headers=None, method='POST', **kw):
        return app.test_request_context('/x', method=method, headers=headers or {},
                                        environ_overrides={**PEER, 'REMOTE_ADDR': '127.0.0.1'}, **kw)
    return make


def _who():
    return ca.request_attribution(request, state.agent_sessions, state.tracked_processes)


# ── the answer itself ───────────────────────────────────────────────────────

@pytest.mark.parametrize('headers', [{}, ORIGIN])
def test_broken_chain_naming_a_live_chat_is_claimed(call, ctx, headers):
    with ctx(headers):
        att = _who()
    assert (att.status, att.session_id, att.pid) == (ca.CLAIMED, 'sess-1', None)


def test_attribute_caller_itself_never_answers_claimed(call):
    att = ca.attribute_caller('127.0.0.1', PEER_PORT, SERVER_PORT, {SESSION_PID: 'sess-1'})
    assert (att.status, att.session_id, att.claim) == (ca.UNATTRIBUTED, '', 'sess-1')


def test_intact_chain_stays_attributed(call, ctx):
    call(env={'CLAYRUNE_SESSION_ID': 'somebody-else'}, pid=CURL_PID)
    with ctx():
        assert (_who().status, _who().session_id) == (ca.ATTRIBUTED, 'sess-1')


@pytest.mark.parametrize('env', [{}, {'CLAYRUNE_SESSION_ID': 'gone'}, PermissionError('no'),
                                 {'CLAYRUNE_SESSION_ID': ' '}])
def test_no_live_chat_in_the_environment_is_as_before(call, ctx, env):
    call(env=env)
    with ctx():
        assert _who().status == ca.UNATTRIBUTED


def test_ended_chat_is_as_before(call, ctx):
    state.agent_sessions['sess-1']['proc'] = SimpleNamespace(pid=SESSION_PID, poll=lambda: 0)
    with ctx():
        assert _who().status == ca.UNATTRIBUTED


def test_a_browser_page_is_never_claimed(call, ctx):
    with ctx(PAGE):
        assert _who().status == ca.UNATTRIBUTED


def test_a_child_of_the_server_is_never_claimed(call, ctx):
    call(parents={LOST_PID: [OWN_PID]})
    with ctx(ORIGIN):
        assert _who().status == ca.UNATTRIBUTED


def test_a_jobs_own_variable_wins_over_an_inherited_one(call, ctx):
    call(env={ca.JOB_SESSION_ENV: 'sess-1', 'CLAYRUNE_SESSION_ID': 'gone'})
    with ctx():
        assert (_who().status, _who().session_id) == (ca.CLAIMED, 'sess-1')


@pytest.mark.parametrize('stranger', ['gone', '', ' '])
def test_a_job_variable_of_a_stranger_does_not_hide_the_own_chat(call, ctx, stranger):
    call(env={ca.JOB_SESSION_ENV: stranger, 'CLAYRUNE_SESSION_ID': 'sess-1'})
    with ctx():
        assert (_who().status, _who().session_id) == (ca.CLAIMED, 'sess-1')


@pytest.mark.parametrize('given', [None, {ca.JOB_SESSION_ENV: 'starter', 'PATH': 'x'}])
def test_a_chat_does_not_inherit_the_servers_job_variable(call, monkeypatch, given):
    from mc.agent_spawn import _identity_env
    monkeypatch.setenv(ca.JOB_SESSION_ENV, 'starter')
    env = _identity_env(given, 'sess-1')
    assert ca.JOB_SESSION_ENV not in env and env['CLAYRUNE_SESSION_ID'] == 'sess-1'
    assert os.environ[ca.JOB_SESSION_ENV] == 'starter'


def test_a_job_command_gets_its_chats_id(tmp_path):
    from mc import agent_jobs
    seen = {}

    def popen(argv, **kw):
        seen.update(kw)
        raise OSError('far enough')
    with pytest.raises(OSError):
        agent_jobs.start_job(project_id='p1', session_id='sess-1', command='true', cwd=str(tmp_path),
                             timeout_minutes=1, log_dir=tmp_path, popen=popen)
    assert seen['env'][ca.JOB_SESSION_ENV] == 'sess-1'
    assert seen['env'].get('CLAYRUNE_SESSION_ID') == os.environ.get('CLAYRUNE_SESSION_ID')


# ── places that refuse or downgrade an agent ────────────────────────────────

def _safety():
    from mc.project_safety_settings import is_agent_caller
    return is_agent_caller()


def _human_only():
    from mc.human_only_gate import refuse_non_human
    return refuse_non_human('do this') is not None


def _reader():
    from mc.human_only_gate import is_human_reader
    return not is_human_reader()


def _dashboard():
    from mc.browser_route_access import refuse_dashboard
    return refuse_dashboard('do this') is not None


def _raw_read():
    from mc.browser_route_access import raw_read_allowed
    return not raw_read_allowed()


def _capture():
    from mc.blueprints.desk_capture_routes import _human_typed
    return not _human_typed()


def _desk_chat():
    from mc.desk_dispatch import chat_caller_refusal
    return chat_caller_refusal() is not None


def _prohibition():
    from mc.user_prohibitions import _from_person
    api = SimpleNamespace(agent_sessions=state.agent_sessions, tracked_processes=state.tracked_processes)
    return not _from_person(request, api)


def _plan_read():
    from mc.blueprints.plan_routes import get_plan
    out = get_plan('p1', 'sess-1')
    return isinstance(out, tuple) and out[1] == 403


REFUSERS = [_safety, _human_only, _reader, _dashboard, _raw_read, _capture, _desk_chat,
            _prohibition, _plan_read]


@pytest.mark.parametrize('refused', REFUSERS)
def test_gate_refuses_a_claimed_caller_and_still_serves_a_person(call, ctx, monkeypatch, refused):
    from mc.blueprints import agent_routes as ar
    monkeypatch.setattr(ar, 'agent_sessions', state.agent_sessions)
    monkeypatch.setattr(ar, 'tracked_processes', state.tracked_processes)
    monkeypatch.setattr(unattended, 'agent_sessions', {})
    with ctx(ORIGIN, base_url='http://localhost:5199'):
        assert refused() is True
    # The same process with the header every browser page sends: a person.
    with ctx(PAGE, base_url='http://localhost:5199'):
        assert refused() is False
    # An older browser, not started from a chat's shell.
    call(env={})
    with ctx(ORIGIN, base_url='http://localhost:5199'):
        assert refused() is False


@pytest.mark.parametrize('body,headers', [
    ({'task': 't'}, ORIGIN), ({'task': 't', 'source': 'ui'}, {}), ({'task': 't', 'client': 'mobile'}, {})])
def test_dispatch_is_unattended_and_records_and_wakes_the_chat(client, call, monkeypatch, body, headers):  # noqa: F811
    captured = _stub_dispatch(monkeypatch)
    r = client.post('/api/project/p1/agent/dispatch', json=body, headers=headers, environ_overrides=PEER)
    assert r.status_code == 200
    assert (captured['trigger_type'], captured['source']) == ('dispatch', 'agent')
    assert (captured['spawned_by'], captured['notify_session']) == ('sess-1', 'sess-1')


@pytest.mark.parametrize('headers', [{}, ORIGIN])
def test_send_that_starts_a_child_is_unattended(rig, call, headers):  # noqa: F811
    r = rig.client.post('/api/project/p1/agent/send', json={'message': 'hi'}, headers=headers,
                        environ_overrides=PEER)
    assert r.status_code == 200
    assert (rig.captured['trigger_type'], rig.captured['source']) == ('dispatch', 'agent')


def test_send_from_a_page_stays_a_persons(rig, call):  # noqa: F811
    r = rig.client.post('/api/project/p1/agent/send', json={'message': 'hi'}, headers=PAGE,
                        environ_overrides=PEER)
    assert r.status_code == 200
    assert (rig.captured['trigger_type'], rig.captured['source']) == ('manual', '')


def test_job_route_refuses_a_claimed_caller_for_another_chat(client, call):  # noqa: F811
    r = client.post('/api/project/p1/agent/other/job', json={'command': 'true'}, headers=ORIGIN,
                    environ_overrides=PEER)
    assert r.status_code == 403
    assert 'its own session' in r.get_json()['error']


def test_hivemind_records_the_claimed_creator(call, ctx):
    from mc.hivemind_lineage import creator_of_request
    with ctx():
        assert creator_of_request(request) == 'sess-1'


@pytest.mark.parametrize('writing', [False, True])
def test_test_run_records_refuse_a_claimed_caller(call, ctx, monkeypatch, writing):
    from mc.blueprints import test_run_routes as routes
    monkeypatch.setattr(routes, '_load_project', lambda pid: {'id': pid, 'project_path': '.'})
    with ctx(ORIGIN), pytest.raises(routes.IngestRefused):
        routes._scope('p1', writing=writing)
    if not writing:
        with ctx(PAGE):
            assert routes._scope('p1')[1] is None


# ── places that give something to an attributed caller ──────────────────────

def test_secrets_treat_a_claimed_caller_as_unattended_and_nameless(call, ctx):
    from mc.secrets_caller_attended import classify_caller
    with ctx():
        unattended_, _, owner = classify_caller(request, state.agent_sessions, state.tracked_processes)
        assert (unattended_, owner) == (True, None)
    call(pid=CURL_PID)
    with ctx():            # control: the chat itself
        assert classify_caller(request, state.agent_sessions, state.tracked_processes)[::2] == (False, 'sess-1')


def test_merge_review_is_not_recorded(call, ctx):
    from mc.blueprints.merge_review_routes import _reviewer, gate
    with ctx(), pytest.raises(gate.ReviewRefused):
        _reviewer()


def test_mcp_identity_is_refused(call, ctx):
    from mc.clayrune_mcp.identity import resolve_caller
    with ctx():
        assert resolve_caller(_who(), 'p1', state.agent_sessions)[0] == 403


def test_browser_grant_and_stop_are_refused(call, ctx, monkeypatch):
    from mc import browser_agent_tabs, browser_route_access as access
    tab = SimpleNamespace(owner='sess-1', control=SimpleNamespace(grant=None))
    monkeypatch.setattr(browser_agent_tabs, 'get_tab', lambda sid: tab)
    with ctx():
        assert access.chat_cli_caller(access.attribution()) is False
        response, status = access.refuse_stop({'session_id': 'tab'})
        assert status == 403 and 'not started directly by the chat' in response.get_json()['message']
    call(pid=CURL_PID)
    with ctx():            # control: the chat itself stops its own tab
        assert access.refuse_stop({'session_id': 'tab'}) is None


def test_agent_read_ask_does_not_take_the_name_from_the_environment(call, ctx):
    from mc.browser_agent_read_ask import caller_session_id
    with ctx():
        assert caller_session_id(None) is None


def test_steward_schedule_is_not_its_own(call, ctx):
    from mc.steward_role_writes import _own_suspension
    state.agent_sessions['sess-1'].update(trigger_type='schedule', trigger_id='row')
    row = {'id': 'row', 'project_id': 'p1'}
    with ctx():
        assert _own_suspension(row, {'enabled': False}) is False
    call(pid=CURL_PID)
    with ctx():
        assert _own_suspension(row, {'enabled': False}) is True


def test_no_test_run_owner_and_no_process_identity(call, ctx, monkeypatch):
    from mc.blueprints import test_run_routes as routes
    from mc.test_run_finalize import peer_process_identity
    monkeypatch.setattr(routes, '_load_project', lambda pid: {'id': pid, 'project_path': '.'})
    with ctx():
        att = _who()
        assert routes.resolve_owner('p1', att) is None
        assert peer_process_identity(att, '127.0.0.1', PEER_PORT, SERVER_PORT,
                                     {SESSION_PID: 'sess-1'}, lambda pid: ('x', 1.0)) is None


def test_no_job_is_named(call, monkeypatch):
    from mc import agent_jobs
    monkeypatch.setattr(agent_jobs, '_jobs', {'sess-1': {
        'pid': SESSION_PID, 'job_id': 'sess-1', 'status': 'running',
        'proc': SimpleNamespace(poll=lambda: None)}})
    assert agent_jobs.requesting_job_id('127.0.0.1', PEER_PORT, SERVER_PORT) is None


def test_backlog_add_waits_as_a_proposal(call, ctx):
    from mc.backlog_proposals import proposer_from_request
    with ctx():
        got = proposer_from_request()
        assert (got['session_id'], got['attended']) == ('', False)
    call(pid=CURL_PID)
    with ctx():
        assert proposer_from_request()['attended'] is True


def test_plan_write_is_refused(call, ctx):
    from mc.blueprints.plan_routes import put_plan
    with ctx(json={'units': []}):
        assert put_plan('p1', 'sess-1')[1] == 403


# ── a real shell, real sockets, the real process table ──────────────────────

_CLIENT = ("import urllib.request,sys;"
           "urllib.request.urlopen('http://127.0.0.1:%s/' % sys.argv[1], timeout=20).read()")


def _git_bash():
    from mc import agent_jobs
    shell = agent_jobs.resolve_shell('bash')
    return shell['path'] if shell['shell'] == 'bash' else None


@pytest.mark.skipif(os.name != 'nt', reason='elsewhere `timeout` stays the parent, so the chain holds')
@pytest.mark.skipif(ca._load_psutil() is None, reason='psutil not installed')
def test_real_command_behind_timeout_under_git_bash_is_claimed():
    from werkzeug.serving import make_server
    bash = _git_bash()
    if not bash:
        pytest.skip('no Git Bash here')
    sessions, seen = {}, []
    app = Flask('claimed')

    @app.route('/')
    def who():
        seen.append(ca.request_attribution(request, sessions, {}))
        return 'ok'

    srv = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # The "chat" waits for a line, so that it is registered before it asks.
    script = 'read _; "$0" -c "$1" "$2"; timeout 30 "$0" -c "$1" "$2"; echo done'
    chat = subprocess.Popen([bash, '-c', script, Path(sys.executable).as_posix(), _CLIENT, str(srv.server_port)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            env={**os.environ, 'CLAYRUNE_SESSION_ID': 'chat'})
    sessions['chat'] = {'proc': chat, 'session_id': 'chat'}
    try:
        out, _ = chat.communicate('go\n', timeout=90)
    finally:
        chat.kill()
        srv.shutdown()
    assert 'done' in out and len(seen) == 2
    assert (seen[0].status, seen[0].session_id) == (ca.ATTRIBUTED, 'chat')
    assert (seen[1].status, seen[1].session_id, seen[1].pid) == (ca.CLAIMED, 'chat', None)
