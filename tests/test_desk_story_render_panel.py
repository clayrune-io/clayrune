"""The storyboard turn sees the render panel and may change only its model pick
(`mc/desk_story_render_panel.py`).

Pinned: the models are priced for the scenes Render would send, blocking scenes are
numbered as on the storyboard, the pick is checked and priced for the board AFTER
the reply's own scene change, and nothing but a price check is ever called.
"""
from __future__ import annotations

import json

import pytest

from mc import desk, desk_engines, desk_story_render_panel as panel_mod
from mc import desk_storyboard
from tests.test_desk_agent_chat import _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401

OWNER = {'kind': 'studio', 'id': 'draft1'}
PIC = {'path': 'desk/library/image/a.png', 'kind': 'image', 'title': 'a', 'src': ''}
FAST, LITE = 'veo-3.1-fast-generate-preview', 'veo-3.1-lite-generate-preview'
NOTAKE = 'Higgsfield has not supplied a usable picture contract for this model'
WHY = f'cannot use this picture: {NOTAKE}'


def _scenes(*pictured):
    return [{'id': f's{n}', 'label': f'Beat {n}', 'line': f'Line {n}.', 'duration_sec': 8,
             **({'picture': PIC} if n in pictured else {})} for n in (1, 2, 3)]


@pytest.fixture
def board(monkeypatch):
    """A saved board, and a price check that refuses pictures on Higgsfield."""
    state = {'scenes': _scenes(2, 3), 'asked': []}
    monkeypatch.setattr(desk_storyboard, 'get_storyboard', lambda *_: {'scenes': state['scenes'], 'rev': 1})
    monkeypatch.setattr(desk_engines, 'connection',
                        lambda engine_id, project_id=None: {'ready': engine_id in ('google', 'higgsfield_mcp')})

    def estimate_render(d, *, unattended=False, board=None):
        state['asked'].append((d, unattended))
        chosen = [s for s in board['scenes'] if s['id'] in d.get('scene_ids', [x['id'] for x in board['scenes']])]
        if d['engine_id'] == 'higgsfield_mcp':
            bad = [f'scene {i} ({s["label"]}) cannot use this picture: {NOTAKE}'
                   for i, s in enumerate(chosen, 1) if s.get('picture')]
            if bad:
                raise desk_engines.Refused('invalid_input', '; '.join(bad), 400, problems=bad)
        return {'estimate': {'usd': 0.5 * len(chosen)}, 'refusal': None}

    monkeypatch.setattr(desk_engines, 'estimate_render', estimate_render)
    return state


def _panel(**over):
    return {'engine_id': 'higgsfield_mcp', 'model_id': 'seedance_2_5', 'aspect_ratio': '16:9',
            'selected': [], 'shown': 'scene 2 cannot use this picture', **over}


def _say(client, answer, reply, change=None, pick=None, message='why will it not render?', render=None, scenes=None):
    answer['text'] = json.dumps({'reply': reply, 'change': change, 'render_pick': pick})
    scenes = scenes or _scenes(2, 3)
    context = {'story': '', 'scenes': scenes, 'render': render or _panel()}
    place = {'surface': 'storyboard', 'campaign_id': None, 'piece_id': None, 'board': OWNER, 'scene': None}
    response = _send(client, message, place=place, context=context)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_the_turn_carries_the_pick_and_a_price_per_connected_video_model(rig, board):
    client, calls, answer, _ = rig
    out = _say(client, answer, 'Scenes 2 and 3 have pictures.')
    assert 'change' not in out and 'render_pick' not in out and 'outcome' not in out
    render = json.loads(calls[0]['stdin_text'])['storyboard']['render']
    assert render['pick'] == {'engine_id': 'higgsfield_mcp', 'model_id': 'seedance_2_5', 'shape': '16:9'}
    assert render['priced_scenes'] == [1, 2, 3] and render['panel_says'] == 'scene 2 cannot use this picture'
    rows = {r['model_id']: r for r in render['models']}
    assert set(rows) == {'seedance_2_5', 'kling3_0', 'veo-3.1-generate-preview', FAST, LITE}
    assert rows['seedance_2_5']['picked'] and rows['seedance_2_5']['blocked'] == [{'scenes': [2, 3], 'why': WHY}]
    assert rows[FAST]['price'] == '$1.50'
    assert 'render_pick' in calls[0]['prompt']
    assert all(unattended is False for _, unattended in board['asked'])


def test_blocked_scenes_keep_their_board_numbers_when_only_some_are_selected(rig, board):
    client, calls, answer, _ = rig
    _say(client, answer, 'ok', render=_panel(selected=['s3']))
    render = json.loads(calls[0]['stdin_text'])['storyboard']['render']
    assert render['priced_scenes'] == [3] and render['selected_only'] is True
    seedance = next(r for r in render['models'] if r['model_id'] == 'seedance_2_5')
    assert seedance['blocked'] == [{'scenes': [3], 'why': WHY}]


def test_a_pick_is_returned_with_the_price_the_user_will_confirm(rig, board):
    client, _, answer, _ = rig
    out = _say(client, answer, 'Switching.', pick={'engine_id': 'google', 'model_id': FAST},
               message='use veo fast')
    assert out['render_pick'] == {'engine_id': 'google', 'model_id': FAST} and 'change' not in out
    line = out['outcome']['summary']
    assert 'Veo 3.1 Fast. Price for 3 scenes: $1.50. You confirm it when you press Render' in line
    assert _thread(client)[1]['outcome']['summary'] == line


def test_a_pick_is_priced_for_the_board_after_the_same_replys_change(rig, board):
    client, _, answer, _ = rig
    with desk._store_lock:   # the change is checked against the saved pictures
        store = desk._read_store(strict=True)
        store.setdefault('storyboards', {})['studio:draft1'] = {'rev': 1, 'scenes': board['scenes']}
        desk._write_store(store)
    change = {'edit': [{'scene': 2, 'picture': None}, {'scene': 3, 'picture': None}]}
    out = _say(client, answer, 'Cleared and switched.', change=change,
               pick={'engine_id': 'higgsfield_mcp', 'model_id': 'seedance_2_5'}, message='clear them, keep seedance')
    assert [s.get('picture') for s in out['change']['scenes'][1:]] == [None, None]
    assert 'Price for 3 scenes: $1.50' in out['outcome']['summary']


def test_a_pick_that_still_cannot_render_says_why(rig, board):
    client, _, answer, _ = rig
    out = _say(client, answer, 'Kling then.', pick={'engine_id': 'higgsfield_mcp', 'model_id': 'kling3_0'},
               message='use kling')
    assert f'It cannot render these scenes as they are: {WHY}' in out['outcome']['summary']


@pytest.mark.parametrize('pick', [
    {'engine_id': 'higgsfield', 'model_id': 'minimax/hailuo-2.3/standard/text-to-video'},   # not connected
    {'engine_id': 'google', 'model_id': 'gemini-3-pro-image'},                              # not a video model
    'veo',
])
def test_a_pick_the_panel_cannot_take_refuses_the_whole_reply(rig, board, pick):
    client, _, answer, _ = rig
    out = _say(client, answer, 'Done.', change={'remove': [1]}, pick=pick, message='switch')
    assert 'change' not in out and 'render_pick' not in out
    assert out['outcome']['status'] == 'failed' and out['outcome']['note']


def test_no_render_panel_means_no_price_check(rig, board):
    client, calls, answer, _ = rig
    answer['text'] = json.dumps({'reply': 'Hi.', 'change': None})
    place = {'surface': 'storyboard', 'campaign_id': None, 'piece_id': None, 'board': OWNER, 'scene': None}
    response = _send(client, 'hi', place=place, context={'story': '', 'scenes': _scenes()})
    assert response.status_code == 200
    assert 'render' not in json.loads(calls[0]['stdin_text'])['storyboard']
    assert not board['asked']


def test_estimate_render_prices_a_board_that_is_not_saved(env, monkeypatch):
    monkeypatch.setattr(desk_storyboard, 'get_storyboard', lambda *_: {'scenes': [], 'rev': 0})
    request = {'owner': OWNER, 'engine_id': 'google', 'model_id': LITE, 'aspect_ratio': '16:9'}
    out = desk_engines.estimate_render(request, board={'scenes': _scenes(), 'rev': 1})
    assert panel_mod.money(out) == '$1.20' and out['plan']['clips'] == 3
