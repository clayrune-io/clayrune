"""What the storyboard agent may see and pick beside the scenes
(`mc/desk_story_picture_lists.py`, `mc/desk_story_render_clips.py`,
`mc/desk_story_avatars.py`), after Ron's live try on 2026-12-13: the agent could not
open two pictures attached in an EARLIER message (both "image.png"), could not watch
the board's test render, and had no way to use Clayrune's clay figures.

Pinned:

  * a picture attached in an earlier message of the Desk conversation is on the
    turn's exact-file allowlist, and the read guard opens it and nothing beside it;
  * two pictures with the same name are told apart by path, message and position;
  * the board's newest render's clips are cut into frames the agent may open, and a
    library clip the message names by its bare file name is too;
  * the clay avatars are listed and readable; picking one copies it into the
    library as PNG only once the whole change validates; an unknown name, a
    traversal or a file in the figures folder that is not a listed figure is refused.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mc import desk_engines, desk_research, desk_story
from mc import desk_read_guard as guard
from mc import desk_story_media as media
from tests.test_desk_agent_chat import rig  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401
from tests.test_desk_agent_place_story import PNG, _answer, _attached, _say, _uploads
from tests.test_desk_story_media import _fake_ffmpeg

OWNER = {'kind': 'studio', 'id': 'draft1'}
SCENES = [{'id': 'sc1', 'label': 'Open', 'line': 'A desk.', 'duration_sec': 4},
          {'id': 'sc2', 'label': 'Turn', 'line': 'The door opens.', 'duration_sec': 5},
          {'id': 'sc3', 'label': 'Close', 'line': 'Fade out.', 'duration_sec': 3}]
RENDER = 'desk/library/video/Generated/gen-64e55566ad-0.mp4'


@pytest.fixture
def seeing(rig, monkeypatch):  # noqa: F811
    """The rig, on an engine that can open files."""
    monkeypatch.setattr(desk_research, 'capability', lambda *_a, **_k: {'toolless': False, 'reason': ''})
    return rig


def _block(calls):
    return json.loads(calls[-1]['stdin_text'])['storyboard']


def _verdict(readable, path):
    out = guard.decide(None, {'tool_name': 'Read', 'tool_input': {'file_path': path}}, readable=readable)
    return out['hookSpecificOutput']['permissionDecision']


# -- 1. pictures attached in earlier messages ------------------------------------------------

def test_a_picture_attached_in_an_earlier_message_is_readable_and_nothing_beside_it(seeing):
    client, calls, answer, _ = seeing
    earlier = _attached('aaaaaaaaaa')
    stranger = _attached('9999999999')        # saved by the upload route, never attached here
    answer['text'] = _answer('Got it.')
    assert _say(client, 'here is a picture', attachments=[{'path': earlier, 'name': 'image.png'}]).status_code == 200
    assert _say(client, 'what is in the picture I sent?').status_code == 200
    block = _block(calls)
    row = block['attached_pictures'][0]
    assert {k: row[k] for k in ('name', 'path', 'message', 'position')} == \
        {'name': 'image.png', 'path': 'agent_aaaaaaaaaa.png', 'message': 1, 'position': 1}
    readable = calls[-1]['readable']
    assert row['file'] == earlier and earlier in readable and stranger not in readable
    assert _verdict(readable, earlier) == 'allow'
    assert _verdict(readable, stranger) == 'deny'
    assert _verdict(readable, str(Path(earlier).parent)) == 'deny'
    assert 'Read tool' in calls[-1]['prompt'] and '"position"' in calls[-1]['prompt']


def test_two_pictures_with_the_same_name_are_told_apart(seeing):
    client, calls, answer, _ = seeing
    first = _attached('aaaaaaaaaa')
    second, third = _attached('bbbbbbbbbb'), _attached('cccccccccc')
    answer['text'] = _answer('Got it.')
    _say(client, 'one', attachments=[{'path': first, 'name': 'image.png'}])
    _say(client, 'two more', attachments=[{'path': second, 'name': 'image.png'}, {'path': third, 'name': 'image.png'}])
    rows = [{k: r[k] for k in ('name', 'path', 'message', 'position')} for r in _block(calls)['attached_pictures']]
    assert rows == [{'name': 'image.png', 'path': 'agent_bbbbbbbbbb.png', 'message': 0, 'position': 1},
                    {'name': 'image.png', 'path': 'agent_cccccccccc.png', 'message': 0, 'position': 2},
                    {'name': 'image.png', 'path': 'agent_aaaaaaaaaa.png', 'message': 1, 'position': 1}]
    assert {first, second, third} <= set(calls[-1]['readable'])
    # and the earlier one, by its stored name, can be set on a scene
    answer['text'] = _answer('Used the first one.', {'scene': {'picture': 'agent_aaaaaaaaaa.png'}})
    out = _say(client, 'use the first image for scene 2', scene=2).get_json()
    assert out['change']['scene']['picture']['path'].startswith('desk/library/image/Storyboards/image-')


# -- 2. render clips and named library clips ------------------------------------------------

def _clip(rel):
    f = _uploads() / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b'mp4')
    return f.resolve()


def _render_store(owner=OWNER, outputs=(), created='2026-12-13T10:00:00Z', rid='r1', store=None):
    store = store or {'version': desk_engines.STORE_VERSION, 'jobs': {}, 'idem': {}, 'limits': {}, 'renders': {},
                      'render_idem': {}}
    store['jobs'][f'job-{rid}'] = {'outputs': [{'path': p} for p in outputs]}
    store['renders'][rid] = {'owner': owner, 'created_at': created,
                             'children': [{'scene_id': 'sc2', 'job_id': f'job-{rid}'}],
                             'scene_order': [{'id': 'sc2', 'label': 'Turn'}], 'outputs': []}
    Path(str(desk_engines.JOBS_PATH)).write_text(json.dumps(store), encoding='utf-8')
    return store


def test_the_newest_render_clip_is_cut_into_frames_the_agent_may_open(seeing, monkeypatch):
    client, calls, answer, _ = seeing
    _fake_ffmpeg(monkeypatch)
    held: list[bool] = []
    real_call = desk_story._call_model
    monkeypatch.setattr(desk_story, '_call_model', lambda provider, **kw: held.append(
        all(Path(p).is_file() for p in kw.get('readable') or [])) or real_call(provider, **kw))
    newest = _clip(RENDER)
    older = _clip('desk/library/video/Generated/gen-old-0.mp4')
    store = _render_store(outputs=[str(Path(RENDER))], created='2026-12-13T10:00:00Z', rid='r2')
    _render_store(outputs=['desk/library/video/Generated/gen-old-0.mp4'], created='2026-12-01T10:00:00Z', rid='r1',
                  store=store)
    answer['text'] = _answer('Watched it.')
    assert _say(client, 'what do you think of the test render?', scenes=SCENES).status_code == 200
    block = _block(calls)
    renders = block['renders']
    assert len(renders) == 1 and renders[0]['path'] == RENDER and renders[0]['scene'] == 2
    frames = [f['file'] for f in renders[0]['frames']]
    assert len(frames) == media.CLIP_FRAMES and set(frames) <= set(calls[-1]['readable'])
    assert held == [True]
    assert str(older) not in json.dumps(block) and str(newest) not in calls[-1]['readable']   # frames, never the mp4
    assert '"renders"' in calls[-1]['prompt']


def test_a_render_of_another_board_is_not_shown(seeing, monkeypatch):
    client, calls, answer, _ = seeing
    _fake_ffmpeg(monkeypatch)
    _clip(RENDER)
    _render_store(owner={'kind': 'studio', 'id': 'other'}, outputs=[RENDER])
    answer['text'] = _answer('Nothing rendered.')
    _say(client, 'seen the render?', scenes=SCENES)
    assert 'renders' not in _block(calls)


def test_a_library_clip_named_by_its_file_name_is_cut_into_frames(seeing, monkeypatch):
    client, calls, answer, _ = seeing
    _fake_ffmpeg(monkeypatch)
    _clip(RENDER)
    answer['text'] = _answer('Watched it.')
    _say(client, 'watch gen-64e55566ad-0.mp4 and also nothing-here.mp4 please', scenes=SCENES)
    refs = _block(calls)['referenced']
    assert [r['path'] for r in refs] == [RENDER] and len(refs[0]['frames']) == media.CLIP_FRAMES
    assert set(f['file'] for f in refs[0]['frames']) <= set(calls[-1]['readable'])


def test_a_bare_name_never_reaches_outside_the_library(seeing, monkeypatch):
    client, calls, answer, _ = seeing
    _fake_ffmpeg(monkeypatch)
    outside = _uploads() / 'gen-64e55566ad-0.mp4'           # in uploads, but not in the material library
    outside.write_bytes(b'mp4')
    answer['text'] = _answer('ok')
    _say(client, 'watch gen-64e55566ad-0.mp4 or ../gen-64e55566ad-0.mp4', scenes=SCENES)
    assert 'referenced' not in _block(calls)


# -- 3. the clay avatars ---------------------------------------------------------------------

@pytest.fixture
def figures(tmp_path, monkeypatch):
    from PIL import Image
    from mc import characters
    folder = tmp_path / 'avatars'
    folder.mkdir()
    for name in ('baker', 'gardener'):
        Image.new('RGBA', (8, 8), (200, 120, 60, 255)).save(folder / f'{name}.webp', format='WEBP')
    (folder / 'secret.png').write_bytes(PNG)                         # in the folder, but not a figure
    Image.new('RGB', (8, 8)).save(tmp_path / 'outside.webp', format='WEBP')
    monkeypatch.setattr(characters, 'AVATARS_DIR', str(folder))
    return folder


def test_the_avatars_are_listed_and_readable(seeing, figures):
    client, calls, answer, _ = seeing
    answer['text'] = _answer('ok')
    _say(client, 'which clay figures do we have?')
    rows = _block(calls)['avatars']
    assert [{k: r[k] for k in ('name', 'path')} for r in rows] == \
        [{'name': 'baker', 'path': 'avatar:baker'}, {'name': 'gardener', 'path': 'avatar:gardener'}]
    readable = calls[-1]['readable']
    baker = str((figures / 'baker.webp').resolve())
    assert rows[0]['file'] == baker and baker in readable
    assert _verdict(readable, baker) == 'allow'
    assert _verdict(readable, str((figures / 'secret.png').resolve())) == 'deny'
    assert 'avatar:baker' in calls[-1]['prompt'] or '"avatars"' in calls[-1]['prompt']


def test_picking_an_avatar_copies_it_into_the_library_as_png(seeing, figures):
    client, _, answer, _ = seeing
    folder = _uploads() / 'desk/library/image/Storyboards'
    answer['text'] = _answer('The baker it is.', {'scene': {'picture': 'avatar:baker'}})
    out = _say(client, 'use the baker on scene 2', scene=2)
    assert out.status_code == 200, out.get_json()
    ref = out.get_json()['change']['scene']['picture']
    assert ref['path'].startswith('desk/library/image/Storyboards/baker') and ref['path'].endswith('.png')
    copies = list(folder.iterdir())
    assert len(copies) == 1 and copies[0].read_bytes().startswith(b'\x89PNG\r\n\x1a\n')


@pytest.mark.parametrize('value', ['avatar:nobody', 'avatar:../outside', 'avatar:secret', 'avatar:baker.webp',
                                   'avatar:', 'avatar:..\\outside', 'avatar:C:/Windows/win'])
def test_an_avatar_that_is_not_a_listed_figure_is_refused(seeing, figures, value):
    client, _, answer, _ = seeing
    folder = _uploads() / 'desk/library/image/Storyboards'
    answer['text'] = _answer('Done.', {'scene': {'picture': value}})
    out = _say(client, 'x', scene=2).get_json()
    assert 'change' not in out and f'"{value}"' in out['turns'][1]['outcome']['note']
    assert not folder.is_dir() or not any(folder.iterdir())


def test_an_avatar_is_copied_only_when_the_whole_change_validates(seeing, figures):
    client, _, answer, _ = seeing
    folder = _uploads() / 'desk/library/image/Storyboards'
    answer['text'] = _answer('Done.', {'edit': [{'scene': 2, 'picture': 'avatar:baker'}], 'remove': [9]})
    out = _say(client, 'x').get_json()
    assert 'change' not in out
    assert not folder.is_dir() or not any(folder.iterdir())


def test_the_studio_chat_offers_the_same_avatars(figures, tmp_path, monkeypatch):
    from flask import Flask
    from mc.blueprints import desk_routes
    from tests.test_desk_story_media import _chat, _save, _sent
    app = Flask(__name__)
    app.config['TESTING'] = True
    desk_routes.wire(load_projects_fn=lambda: [], load_project_fn=lambda pid: None,
                     store_path=tmp_path / 'studio.json', signals_path=tmp_path / 'sig.jsonl', uploads_root=tmp_path)
    app.register_blueprint(desk_routes.bp)
    calls: list[dict] = []
    monkeypatch.setattr(desk_story, '_call_model',
                        lambda provider, **kw: calls.append(kw) or json.dumps({'reply': 'ok', 'change': None}))
    monkeypatch.setattr(media, 'blind_reason', lambda provider, project: '')
    client = app.test_client()
    scenes = _save(client, [None])
    assert _chat(client, scenes).status_code == 200
    rows = _sent(calls)['avatars']
    assert [r['path'] for r in rows] == ['avatar:baker', 'avatar:gardener']
    assert str((figures / 'gardener.webp').resolve()) in calls[-1]['readable']
