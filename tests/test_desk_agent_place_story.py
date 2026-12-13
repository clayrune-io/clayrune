"""The storyboard as a place of the one Desk conversation (`mc/desk_agent_place_story.py`).

Pinned: one model call per message; a question carries no change; a change comes
back validated by the storyboard's own rules and is limited to the selected scene
when there is one; an unusable change keeps the reply and says beside it that it
was not applied;
bad input is refused before the model is called; the old storyboard thread is
neither read nor written.
"""
from __future__ import annotations

import json

import pytest

from mc import desk, desk_story
from tests.test_desk_agent_chat import _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import _reply, env  # noqa: F401

SCENES = [{'label': 'Open', 'line': 'A desk.', 'duration_sec': 4},
          {'label': 'Turn', 'line': 'The door opens.', 'duration_sec': 5},
          {'label': 'Close', 'line': 'Fade out.', 'duration_sec': 3}]
OWNER = {'kind': 'studio', 'id': 'draft1'}


def _place(scene=None, **over):
    return {'surface': 'storyboard', 'campaign_id': None, 'piece_id': None,
            'board': OWNER, 'scene': scene, **over}


def _say(client, message='Why does scene 2 work?', scene=None, scenes=SCENES, **over):
    return _send(client, message, place=over.pop('place', _place(scene)),
                 context=over.pop('context', {'story': 'A story.', 'scenes': scenes}), **over)


def _answer(reply, change=None):
    return json.dumps({'reply': reply, 'change': change})


def test_a_question_is_one_call_with_the_board_as_data_and_no_change(rig):
    client, calls, answer, _ = rig
    answer['text'] = _answer('The door is a reveal.')
    response = _say(client, scene=2)
    assert response.status_code == 200, response.get_json()
    out = response.get_json()
    assert 'change' not in out
    assert out['turns'][1]['text'] == 'The door is a reveal.'
    assert len(calls) == 1
    block = json.loads(calls[0]['stdin_text'])['storyboard']
    assert block['selected_scene'] == 2 and block['story'] == 'A story.' and len(block['scenes']) == 3
    assert 'The door opens.' not in calls[0]['prompt']
    saved = _thread(client)
    assert saved[0]['place']['board'] == OWNER and saved[0]['place']['scene'] == 2


def test_with_a_scene_selected_only_that_scene_can_change(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('Shortened it.', {'scene': {'line': 'Door.'}, 'remove': [1]})
    out = _say(client, 'shorter', scene=2).get_json()
    assert out['change']['mode'] == 'scene' and out['change']['scene_number'] == 2
    assert out['change']['scene'] == {'label': 'Turn', 'line': 'Door.', 'duration_sec': 5}
    assert 'scenes' not in out['change']


def test_with_none_selected_a_sparse_change_returns_the_whole_list(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('Cut the opener.', {'remove': [1]})
    out = _say(client, 'drop scene 1').get_json()
    assert out['change']['mode'] == 'board'
    assert [s['label'] for s in out['change']['scenes']] == ['Turn', 'Close']
    assert out['change']['summary']


def test_an_unusable_change_keeps_the_reply_and_says_it_was_not_applied(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('I removed scene 9.', {'remove': [9]})
    out = _say(client, 'drop scene 9').get_json()
    assert 'change' not in out
    for turn in (out['turns'][1], _thread(client)[1]):
        assert turn['outcome']['status'] == 'failed' and turn['outcome']['note']
        assert turn['text'] == 'I removed scene 9.'


def test_a_long_reply_cannot_push_the_rejection_out(rig):
    client, calls, answer, _ = rig
    answer['text'] = _answer('x' * 6000, {'remove': [9]})
    out = _say(client, 'drop scene 9').get_json()
    note = out['turns'][1]['outcome']['note']
    assert note and _thread(client)[1]['outcome'] == {'kind': 'change', 'status': 'failed', 'note': note}
    # The next turn tells the model it did not happen.
    answer['text'] = _answer('Right.')
    assert _say(client, 'did you?').status_code == 200
    assert f'[change not applied, the whole change was refused and nothing on the storyboard changed: {note}]' in json.loads(calls[-1]['stdin_text'])['conversation'][-1]['text']


@pytest.mark.parametrize('over,status', [
    ({'place': _place(surface='home')}, 400),
    ({'place': _place(board={'kind': 'nope', 'id': 'x'})}, 400),
    ({'place': _place(scene=4)}, 400),
    ({'context': None}, 400),
    ({'context': {'story': '', 'scenes': 'none'}}, 400),
    ({'place': _place(board={'kind': 'piece', 'id': 'missing'})}, 400),
])
def test_unusable_input_is_refused_before_the_model_is_called(rig, over, status):
    client, calls, _, _ = rig
    response = _say(client, **over)
    assert response.status_code == status, response.get_json()
    assert not calls


def test_context_without_a_screen_that_takes_it_is_refused(rig):
    client, calls, _, _ = rig
    response = _send(client, context={'story': 'x'})
    assert response.status_code == 400 and not calls


def test_the_old_storyboard_thread_is_neither_read_nor_written(rig):
    client, calls, answer, _ = rig
    old = [{'id': 'old-1', 'role': 'user', 'text': 'OLD BOARD TALK', 'at': '2026-01-01T00:00:00Z'}]
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('storyboards', {})['studio:draft1'] = {'rev': 1, 'scenes': [], 'thread': old}
        desk._write_store(store)
    answer['text'] = _answer('Hello.')
    assert _say(client).status_code == 200
    assert 'OLD BOARD TALK' not in calls[0]['stdin_text']
    with desk._store_lock:
        store = desk._read_store(strict=True)
    assert store['storyboards']['studio:draft1']['thread'] == old


def test_the_media_of_the_turn_reach_the_one_call(rig, monkeypatch):
    client, calls, answer, _ = rig
    from contextlib import contextmanager

    from mc import desk_story_media

    class Media:
        instruction = '\nOPEN THE PICTURES'
        readable = ['C:/tmp/frame.png']

        def apply(self, block):
            block['media'] = 'attached'

    @contextmanager
    def turn_media(*_args):
        yield Media()

    monkeypatch.setattr(desk_story_media, 'turn_media', turn_media)
    answer['text'] = _answer('Seen.')
    assert _say(client, 'look at scene 1').status_code == 200
    assert calls[0]['readable'] == ['C:/tmp/frame.png'] and 'OPEN THE PICTURES' in calls[0]['prompt']
    assert json.loads(calls[0]['stdin_text'])['storyboard']['media'] == 'attached'
    assert desk_story._call_model is not None


def _bound_board(post):
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('campaigns', {})['camp-b'] = {'id': 'camp-b', 'project_id': 'beta'}
        if post is not None:
            store.setdefault('pieces', {})['post-b'] = {'id': 'post-b', 'kind': 'post', 'title': 'T', **post}
        store.setdefault('storyboards', {})['studio:draft1'] = {
            'rev': 1, 'post_id': 'post-b',
            'scenes': [{'id': 's1', 'label': 'BETA SCENE', 'picture': {'path': 'beta.png', 'title': 'BETA PICTURE'}}]}
        desk._write_store(store)


@pytest.mark.parametrize('post', [
    {'project_id': 'beta', 'campaign_id': None},
    {'project_id': 'alpha', 'campaign_id': 'camp-b'},
    None,   # the post is gone: whose board this is cannot be checked
])
def test_a_board_made_for_another_projects_post_is_refused(rig, monkeypatch, post):
    client, calls, _, _ = rig
    from mc import desk_story_media

    def turn_media(*_args):
        raise AssertionError('the stored scenes of another project were opened')

    monkeypatch.setattr(desk_story_media, 'turn_media', turn_media)
    _bound_board(post)
    response = _say(client)
    assert response.status_code == 404, response.get_json()
    assert not calls
    assert _thread(client) == []


def test_a_board_made_for_this_projects_post_answers(rig):
    client, calls, answer, _ = rig
    _bound_board({'project_id': 'alpha', 'campaign_id': None})
    answer['text'] = _answer('Fine.')
    response = _say(client)
    assert response.status_code == 200, response.get_json()
    assert len(calls) == 1


# -- 2026-12-12: an empty board refused every "add" ----------------------------------
# The Desk agent wrote 8 scenes for an empty board, chaining "after" 0, 1, 2 ... 7.
# The contract (ADD_AFTER_RULE) says 0 for every new scene on an empty board, so the
# refusal was correct; what was wrong was the message ("did not say which scene it
# follows") and the reply claiming the scenes were written. A chained "after" was
# briefly accepted (26da3c61) and reverted: it loosened a correct check.

def _eight(afters):
    return {'add': [{'after': a, 'label': f'Beat {i + 1}', 'line': f'Shot {i + 1}.', 'duration_sec': 4}
                    for i, a in enumerate(afters)]}


def test_eight_adds_after_zero_into_an_empty_board_apply_in_order(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('Wrote 8 scenes.', _eight([0] * 8))
    out = _say(client, 'write the scenes', scenes=[]).get_json()
    assert 'outcome' not in out['turns'][1] or out['turns'][1]['outcome']['status'] == 'proposed', out['turns'][1]
    assert out['change']['mode'] == 'board'
    assert [s['label'] for s in out['change']['scenes']] == [f'Beat {i}' for i in range(1, 9)]
    assert out['change']['numbers']['added'] == list(range(1, 9))


def test_two_adds_after_the_last_scene_land_in_order(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('Added two.', {'add': [{'after': 3, 'label': 'A', 'line': 'a.', 'duration_sec': 2},
                                                    {'after': 3, 'label': 'B', 'line': 'b.', 'duration_sec': 2}]})
    out = _say(client, 'add two at the end').get_json()
    assert [s['label'] for s in out['change']['scenes']] == ['Open', 'Turn', 'Close', 'A', 'B']


def _refused(client, answer, adds, scenes):
    answer['text'] = _answer('Added.', {'add': adds})
    out = _say(client, 'add', scenes=scenes).get_json()
    assert 'change' not in out
    assert out['turns'][1]['outcome']['status'] == 'failed'
    return out['turns'][1]['outcome']['note']


def test_a_chained_after_on_an_empty_board_is_refused_and_names_the_bad_number(rig):
    client, _, answer, _ = rig
    note = _refused(client, answer, _eight(list(range(8)))['add'], [])
    assert '"after": 1' in note and 'scene 1 does not exist' in note
    assert 'every new scene uses "after": 0' in note
    assert 'did not say which scene' not in note


def test_a_chain_past_the_end_of_a_board_is_refused_and_names_the_bad_number(rig):
    client, _, answer, _ = rig
    note = _refused(client, answer, [{'after': 3, 'label': 'A', 'line': 'a.', 'duration_sec': 2},
                                     {'after': 4, 'label': 'B', 'line': 'b.', 'duration_sec': 2}], SCENES)
    assert '"after": 4' in note and 'scene 4 does not exist' in note and 'has 3 scenes' in note


@pytest.mark.parametrize('afters', [[1], [0, 2], [-1]], ids=['first-past-end', 'skips-a-number', 'negative'])
def test_an_add_naming_a_scene_that_is_not_there_is_refused(rig, afters):
    client, _, answer, _ = rig
    adds = [{'after': a, 'label': 'X', 'line': 'x.', 'duration_sec': 2} for a in afters]
    assert 'does not exist' in _refused(client, answer, adds, [])


def test_an_add_without_after_says_it_did_not_say_which_scene(rig):
    client, _, answer, _ = rig
    note = _refused(client, answer, [{'label': 'X', 'line': 'x.', 'duration_sec': 2}], [])
    assert 'did not say which scene it follows' in note


# -- the agent sets a scene's picture (desk_story_change_picture) -------------------------

IMG = 'desk/library/image/Storyboards/{}.png'
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 20


def _uploads():
    from pathlib import Path
    from mc import desk_pieces
    return Path(desk_pieces.UPLOADS_ROOT)


def _library(name):
    f = _uploads() / IMG.format(name)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(PNG)


def _attached(stem):
    f = _uploads() / f'agent_{stem}.png'
    f.write_bytes(PNG)
    return str(f.resolve())


def test_the_storyboard_block_lists_the_library_and_the_contract_names_picture(rig):
    client, calls, answer, _ = rig
    _library('a')
    answer['text'] = _answer('ok')
    assert _say(client).status_code == 200
    block = json.loads(calls[-1]['stdin_text'])['storyboard']
    assert [{k: r[k] for k in ('title', 'kind', 'path')} for r in block['library']] == \
        [{'title': 'a.png', 'kind': 'image', 'path': IMG.format('a')}]
    assert 'attached_pictures' not in block
    assert '"picture" sets the scene' in calls[-1]['prompt'] and '"attached_pictures"' in calls[-1]['prompt']


def test_a_library_picture_is_set_and_cleared_on_the_selected_scene(rig):
    client, _, answer, _ = rig
    _library('a')
    answer['text'] = _answer('Set it.', {'scene': {'picture': IMG.format('a')}})
    out = _say(client, 'use a', scene=2).get_json()
    assert out['change']['scene']['picture']['path'] == IMG.format('a')
    assert out['change']['summary'] == 'Set the picture on scene 2.'
    answer['text'] = _answer('Swapped and cleared.', {'edit': [{'scene': 1, 'picture': IMG.format('a')}, {'scene': 3, 'line': 'Out.'}]})
    ch = _say(client, 'board').get_json()['change']
    assert ch['scenes'][0]['picture']['path'] == IMG.format('a') and 'picture' not in ch['scenes'][2]


def test_a_bad_picture_refuses_the_whole_change_and_names_it(rig):
    client, _, answer, _ = rig
    answer['text'] = _answer('Done.', {'edit': [{'scene': 1, 'line': 'New.'}, {'scene': 2, 'picture': 'https://x.test/a.png'}]})
    out = _say(client, 'x').get_json()
    assert 'change' not in out
    assert '"https://x.test/a.png"' in out['turns'][1]['outcome']['note']


def test_a_picture_attached_in_this_conversation_is_copied_into_the_library(rig):
    client, calls, answer, _ = rig
    path = _attached('abcdef0123')
    answer['text'] = _answer('Used your picture.', {'scene': {'picture': 'agent_abcdef0123.png'}})
    folder = _uploads() / 'desk/library/image/Storyboards'
    before = set(folder.iterdir()) if folder.is_dir() else set()
    out = _say(client, 'use this for scene 2', scene=2, attachments=[{'path': path, 'name': 'hero.png'}])
    assert out.status_code == 200, out.get_json()
    block = json.loads(calls[-1]['stdin_text'])['storyboard']
    assert [{k: r[k] for k in ('name', 'path', 'message', 'position')} for r in block['attached_pictures']] == \
        [{'name': 'hero.png', 'path': 'agent_abcdef0123.png', 'message': 0, 'position': 1}]
    ref = out.get_json()['change']['scene']['picture']
    assert ref['path'].startswith('desk/library/image/Storyboards/hero-') and ref['src']
    new = set(folder.iterdir()) - before
    assert len(new) == 1 and next(iter(new)).read_bytes() == PNG
    # A later message may still name it: the conversation holds it.
    answer['text'] = _answer('Again.', {'scene': {'picture': 'agent_abcdef0123.png'}})
    out = _say(client, 'and scene 3', scene=3).get_json()
    assert out['change']['scene']['picture']['path'].startswith('desk/library/image/Storyboards/hero-')


def test_an_uploads_file_this_conversation_does_not_hold_is_refused(rig):
    client, _, answer, _ = rig
    _attached('9999999999')                   # saved by the upload route, but never attached here
    answer['text'] = _answer('Done.', {'scene': {'line': 'New.', 'picture': 'agent_9999999999.png'}})
    folder = _uploads() / 'desk/library/image/Storyboards'
    out = _say(client, 'x', scene=1).get_json()
    assert 'change' not in out and '"agent_9999999999.png"' in out['turns'][1]['outcome']['note']
    assert not folder.is_dir() or not any(folder.iterdir())
