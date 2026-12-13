"""The agent sets a scene's picture (`mc/desk_story_change_picture.py`).

Pinned: a library path resolves to a ref with `src`; an absolute path, a URL, `..`,
a path outside the library or a missing file is refused and the message names the
path; an attachment is accepted only by the stored name of one this conversation
holds, and is copied into the library's storyboard folder only at `settle`; the
library listing is newest first and bounded; the same path named again is no change.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from mc import desk_pieces, desk_story_change_picture as pic
from mc.desk_pieces import PieceError

IMG = 'desk/library/image/Storyboards/{}.png'
CLIP = 'desk/library/video/Storyboards/{}.mp4'
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 20


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_pieces, 'UPLOADS_ROOT', str(tmp_path))
    for rel in (IMG.format('a'), IMG.format('b'), CLIP.format('clip')):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(PNG)
    return tmp_path


def _attachment(root: Path, stem='0123456789', ext='png') -> str:
    path = root / f'agent_{stem}.{ext}'
    path.write_bytes(PNG)
    return str(path.resolve())


def test_a_library_path_resolves_to_a_ref_the_page_can_draw(root):
    ref = pic.Pictures().resolve(IMG.format('a'), 'scene 1')
    assert isinstance(ref, dict)
    assert ref['path'] == IMG.format('a') and ref['kind'] == 'image' and ref['title'] == 'a.png'
    assert 'serve-image' in (ref['src'] or '')
    clip = pic.Pictures().resolve(CLIP.format('clip'), 'scene 1')
    assert isinstance(clip, dict) and clip['kind'] == 'video'


def test_null_clears_and_only_a_different_path_is_a_change(root):
    pics = pic.Pictures([IMG.format('a'), None])
    assert pics.resolve(None, 'scene 1') is None
    same = pics.resolve(IMG.format('a'), 'scene 1')
    assert not pics.differs(same, pics.saved_path(1))
    assert pics.differs(pics.resolve(IMG.format('b'), 'scene 1'), pics.saved_path(1))
    assert pics.differs(None, pics.saved_path(1)) and not pics.differs(None, pics.saved_path(2))
    assert pics.saved_path(9) is None and pics.saved_path(None) is None


@pytest.mark.parametrize('bad', [
    'C:/Windows/win.ini', '/etc/passwd', 'https://example.com/a.png', '../desk/library/image/Storyboards/a.png',
    'desk/library/image/../../../secret.png', 'desk/library/image/Storyboards/missing.png', 'desk/other/a.png',
    'agent_0123456789.png', 'desk/library/image', 'desk/library/audio/x.png',
])
def test_anything_but_a_library_file_is_refused_and_named(root, bad):
    with pytest.raises(PieceError) as e:
        pic.Pictures().resolve(bad, 'scene 2')
    assert e.value.status == 502
    assert f'"{bad}"' in str(e.value) and 'scene 2' in str(e.value) and 'nothing was changed' in str(e.value)


@pytest.mark.parametrize('bad', ['', '   ', 5, {'path': IMG.format('a')}, ['x']])
def test_a_value_that_is_not_a_path_is_refused(root, bad):
    with pytest.raises(PieceError) as e:
        pic.Pictures().resolve(bad, 'scene 1')
    assert 'material library path' in str(e.value)


def test_an_attachment_this_conversation_holds_is_copied_into_the_library_at_settle(root):
    file = _attachment(root)
    held = pic.attached_pictures([{'name': 'shot.png', 'kind': 'image', 'file': file}])
    assert held == [{'name': 'shot.png', 'path': 'agent_0123456789.png', 'file': file, 'message': 0, 'position': 1}]
    pics = pic.Pictures([None], held)
    picked = pics.resolve('agent_0123456789.png', 'scene 1')
    assert isinstance(picked, pic.Pending) and pics.differs(picked, None)
    folder = root / 'desk/library/image/Storyboards'
    before = set(folder.iterdir())
    ref = pics.settle(picked)
    assert ref is not None
    new = set(folder.iterdir()) - before
    assert len(new) == 1 and next(iter(new)).read_bytes() == PNG
    assert ref['path'].startswith('desk/library/image/Storyboards/shot-') and ref['src']
    # The same attachment on two scenes is one copy.
    assert pics.settle(picked) == ref and len(set(folder.iterdir()) - before) == 1
    # A library copy is an ordinary library path from then on.
    assert pic.Pictures().resolve(ref['path'], 'scene 1')['path'] == ref['path']   # type: ignore[index]


def test_an_uploads_file_the_conversation_does_not_hold_is_refused(root):
    _attachment(root, 'aaaaaaaaaa')
    held = pic.attached_pictures([{'name': 'mine.png', 'kind': 'image', 'file': _attachment(root, 'bbbbbbbbbb')}])
    with pytest.raises(PieceError) as e:
        pic.Pictures([None], held).resolve('agent_aaaaaaaaaa.png', 'scene 1')
    assert '"agent_aaaaaaaaaa.png"' in str(e.value)
    # nor by its absolute path, even one it holds
    with pytest.raises(PieceError):
        pic.Pictures([None], held).resolve(held[0]['file'], 'scene 1')


def test_attached_pictures_come_from_this_message_and_earlier_turns_and_are_rechecked(root, tmp_path):
    now = _attachment(root, '1111111111')
    earlier = _attachment(root, '2222222222')
    gone = _attachment(root, '3333333333')
    os.remove(gone)
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    forged = outside / 'agent_4444444444.png'
    forged.write_bytes(PNG)
    history = [
        {'role': 'user', 'attachments': [{'name': 'old.png', 'kind': 'image', 'path': earlier},
                                         {'name': 'gone.png', 'kind': 'image', 'path': gone},
                                         {'name': 'forged.png', 'kind': 'image', 'path': str(forged)},
                                         {'name': 'notes.md', 'kind': 'text', 'path': earlier}]},
        {'role': 'agent', 'attachments': [{'name': 'x.png', 'kind': 'image', 'path': earlier}]},
    ]
    held = pic.attached_pictures([{'name': 'new.png', 'kind': 'image', 'file': now}], history)
    assert [h['name'] for h in held] == ['new.png', 'old.png']


def test_the_library_listing_is_newest_first_and_bounded(root):
    old = time.time() - 100
    os.utime(root / IMG.format('a'), (old, old))
    rows = pic.library_listing()
    assert {r['path'] for r in rows} == {IMG.format('a'), IMG.format('b'), CLIP.format('clip')}
    assert rows[-1]['path'] == IMG.format('a')
    assert all(set(r) == {'title', 'kind', 'path'} for r in rows)
    assert len(pic.library_listing(limit=1)) == 1


def test_the_summary_names_scenes():
    def numbers(n):
        return ('scenes ' if len(n) > 1 else 'scene ') + ' and '.join(map(str, n))
    assert pic.summary([2], [], numbers) == 'Set the picture on scene 2.'
    assert pic.summary([], [1, 3], numbers) == 'Cleared the pictures on scenes 1 and 3.'
    assert pic.summary([], [], numbers) == ''
