"""The review screen as a place of the one Desk conversation (`mc/desk_agent_place_review.py`).

Pinned: one model call with the version on screen as data; a change request comes
back as an instruction the page offers, and starts nothing; the instruction keeps
the revise route's own length limit; a version of another post is refused.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from mc import desk_pieces as _pieces
from tests.test_desk_agent_chat import _send, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, _piece, _reply, env  # noqa: F401


@pytest.fixture()
def post(rig, env):  # noqa: F811
    piece = _piece('Restore points')
    piece = _pieces.add_version(piece['id'], 'ch-x', body='Restore points keep your work.')
    return rig, piece, piece['versions'][0]['id']


def _say(client, piece, version, message='Is it too long?', **over):
    place = {'surface': 'campaign', 'campaign_id': CID, 'piece_id': piece['id'], 'revise': version}
    return _send(client, message, place=over.pop('place', place), **over)


def test_a_question_is_one_call_and_offers_nothing(post):
    (client, calls, answer, _), piece, version = post
    answer['text'] = json.dumps({'reply': 'No, it is fine.', 'suggest': None})
    response = _say(client, piece, version)
    assert response.status_code == 200, response.get_json()
    assert 'revise' not in response.get_json()
    assert len(calls) == 1
    assert json.loads(calls[0]['stdin_text'])['in_review']['title'] == piece['title']


def test_a_change_request_returns_the_instruction_and_starts_nothing(post, monkeypatch):
    (client, _, answer, _), piece, version = post
    from mc.blueprints import desk_routes
    started = []
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: started.append(a))
    answer['text'] = json.dumps({'reply': 'I can ask for that.', 'revise': 'x' * 1500})
    out = _say(client, piece, version, 'shorten the second paragraph').get_json()
    assert out['revise'] == {'version_id': version, 'note': 'x' * 1000}
    assert out['turns'][1]['revise'] == out['revise']   # it waits on the reply for the person's press
    assert started == []


def test_a_version_that_is_not_on_this_post_is_refused(post):
    (client, calls, _, _), piece, _version = post
    assert _say(client, piece, 'nope').status_code == 404
    assert not calls


@pytest.fixture()
def writer_launches(post, monkeypatch, tmp_path):
    """The real hand-off path: dispatch enabled, a supported Claude engine, hired
    agents, the real tool route and the real dispatch entry. Only the CLI process is
    fake, and it uses the dispatch tool whenever it is given one."""
    from mc import claude_cli_min_version, desk_dispatch, desk_research as research, desk_story, state
    from mc.blueprints import agent_routes
    from tests.test_desk_dispatch import install_dispatch_loopback
    (client, _, _, _), _, _ = post
    launched, runs = [], []
    install_dispatch_loopback(monkeypatch, client, [])
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(agent_routes._engine_pace_dispatch, 'prepare', lambda pid, ref, **kw: (ref, {}))
    monkeypatch.setattr(agent_routes, '_dispatch_agent_internal',
                        lambda pid, task, resume='', **kw: launched.append(task) or 'child-1')
    monkeypatch.setattr(desk_story, '_resolve_engine', lambda *a: SimpleNamespace(provider='claude', model='pinned'))
    monkeypatch.setattr(research, '_claude_guard_supported', lambda *a: True)
    monkeypatch.setattr(claude_cli_min_version, 'installed_version', lambda *a, **k: '2.1.337 (Claude Code)')
    monkeypatch.setattr(research, '_register', lambda *a: None)
    monkeypatch.setattr(research, 'capability', lambda *a: {'toolless': False, 'label': 'test'})
    assert state.CONFIG.get(desk_dispatch.CONFIG_KEY, True) is True

    class Proc:
        pid, returncode = 345, 0

        def __init__(self, cmd, **kw):
            self.cmd, self.env = cmd, kw['env']
            runs.append(self)

        def communicate(self, body=None, timeout=None):
            tools, servers = list(research.TOOLS[:2]), []
            token = self.env.get('CLAYRUNE_DESK_TURN')
            if token:
                sent = client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                                   json={'agent': 'global:posy', 'task': 'Shorten the second paragraph'})
                assert sent.status_code == 200, sent.get_json()
                tools.append(desk_dispatch.TOOL)
                servers = [{'name': 'desk', 'status': 'connected'}]
            return '\n'.join(json.dumps(e) for e in [
                {'type': 'system', 'subtype': 'init', 'tools': tools, 'mcp_servers': servers},
                {'type': 'result', 'result': '{"reply":"Done.","revise":"Shorten it."}'}]), ''

    monkeypatch.setattr(research.subprocess, 'Popen', Proc)
    monkeypatch.setattr(desk_story, '_call_model', lambda provider, **kw: research.run(provider, **kw))
    return launched, runs


def test_a_review_turn_hands_nothing_to_a_writer(post, writer_launches):
    (client, _, _, _), piece, version = post
    launched, runs = writer_launches
    response = _say(client, piece, version, 'have the writer shorten it')
    assert response.status_code == 200, response.get_json()
    assert launched == []
    assert 'CLAYRUNE_DESK_TURN' not in runs[0].env
    assert [t['role'] for t in response.get_json()['turns']] == ['user', 'agent']


def test_the_same_setup_does_hand_work_on_from_the_campaign_itself(post, writer_launches):
    # Without this the test above would pass with a rig that can never launch.
    (client, _, _, _), _, _ = post
    launched, _ = writer_launches
    response = _send(client, 'have the writer shorten it', place={'surface': 'campaign', 'campaign_id': CID})
    assert response.status_code == 200, response.get_json()
    assert len(launched) == 1
