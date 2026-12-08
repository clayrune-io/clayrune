"""`POST .../memory-state/read`: the Forget dialog's read for a caller whose GETs lose the browser headers."""
from __future__ import annotations

from mc import unattended
from tests import managed_caller
from tests.test_caller_attribution import PEER
from tests.test_conversation_forget import TARGET, UI, _forget, _snapshot, env  # noqa: F401

GET = f'/api/project/forgetp/conversation/{TARGET}/memory-state'
READ = GET + '/read'


def _refused(response):
    assert response.status_code == 403, response.get_json()
    assert response.get_json()['error'] == 'human_only'
    assert 'forgotten' not in response.get_json()


def test_caller_with_no_origin_is_refused_before_any_lookup(env):
    _refused(env.client.post(READ, json={}))
    # A project that does not exist answers the same 403, not a 404.
    _refused(env.client.post(f'/api/project/nope/conversation/{TARGET}/memory-state/read', json={}))


def test_managed_agent_is_refused_even_with_an_origin(env, monkeypatch):
    managed_caller.install(monkeypatch, trigger_type='manual', from_session=True)
    _refused(env.client.post(READ, json={}, headers=UI, environ_overrides=PEER))


def test_unattended_run_with_an_origin_is_refused_by_attribution(env, monkeypatch):
    managed_caller.install(monkeypatch, trigger_type='schedule', from_session=True)
    # The Origin switches the unattended check off for this request...
    with env.srv.app.test_request_context(READ, method='POST', headers=UI):
        assert unattended.is_unattended_caller() is False
    # ...so the refusal is the process-tree lookup placing the caller in the run.
    _refused(env.client.post(READ, json={}, headers=UI, environ_overrides=PEER))


def test_person_is_served_while_an_unattended_run_is_live(env, monkeypatch):
    managed_caller.install(monkeypatch, trigger_type='schedule', from_session=False)
    response = env.client.post(READ, json={}, headers=UI, environ_overrides=PEER)
    assert response.status_code == 200, response.get_json()


def test_origin_only_caller_gets_what_the_get_gives_a_reader_and_nothing_is_written(env):
    _forget(env)
    before = _snapshot(env), env.srv._load_agent_log('forgetp'), _home(env)
    # What the phone app sends: Origin on the POST, no Sec-Fetch-* at all.
    posted = env.client.post(READ, json={}, headers=UI)
    assert posted.status_code == 200, posted.get_json()
    assert posted.get_json()['forgotten']['forget_id']
    got = env.client.get(GET, headers={'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'})
    assert got.status_code == 200
    assert posted.get_json() == got.get_json()
    assert (_snapshot(env), env.srv._load_agent_log('forgetp'), _home(env)) == before


def test_get_still_refuses_a_request_without_browser_headers(env):
    _refused(env.client.get(GET))


def _home(env):
    return {p.relative_to(env.home).as_posix(): p.read_bytes()
            for p in env.home.rglob('*') if p.is_file()}
