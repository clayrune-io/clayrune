"""Desk Studio: the agent sets a scene's picture or clip.

A storyboard change from the agent could only set `label`, `line` and
`duration_sec`; the picture of a scene (an image or video of the material library)
had to be attached by hand. This module is the one place that lets a change carry
`picture`, shared by the Studio chat (`desk_story_chat`) and the Desk conversation's
storyboard place (`desk_agent_place_story`):

  * `PICTURE_RULE`        the sentence both instruction texts use to describe the field;
  * `library_listing`     the bounded list of library files the agent can pick by path;
  * `attached_pictures`   the pictures attached in THIS Desk conversation (this message
                          and earlier ones), each re-checked by `desk_agent_attachments`;
  * `Pictures`            one turn's picture context: each sent scene's saved path (to
                          tell a real change from the same file named again), the held
                          attachments, and `resolve` / `settle`.

EVERY library path goes through `desk_storyboard_media.resolve_asset`, so an absolute
path, a URL, `..` or a file outside the library is refused, and the refusal names the
path. One bad path refuses the WHOLE change (the caller lets the PieceError out).

An attachment of this conversation (`agent_<hex>.<ext>`, straight under the uploads
folder) is accepted only by that stored name and only when the conversation holds it.
A Clayrune avatar (`avatar:<name>`) is accepted only when `<name>` is one of the
listed figures (`desk_story_avatars`). `resolve` returns either as PENDING; `settle`
copies it into the library's storyboard folder (the library's own writer,
`save_asset`; an avatar as PNG) once the rest of the change has validated. A change the user then declines or undoes leaves the copy in the library:
accepted (Dave, 2026-12-13), the library is where the user's material lives anyway.

Omitted `picture` = unchanged; `null` = cleared. The ref carries `src` (as a loaded
board does) so the page can draw it without another call."""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any, Callable, Optional, Union

from mc import desk_agent_attachments as _attached
from mc import desk_pieces as _pieces
from mc import desk_story_avatars as _avatars
from mc import desk_storyboard as _sb
from mc import desk_storyboard_media as _media
from mc.core import _log

PieceError = _sb.PieceError

LIBRARY_LIMIT = 40
MAX_ATTACHED = 10

PICTURE_RULE = ('"picture" sets the scene\'s picture or clip. Its value is a "path" copied exactly from the input: a '
                'scene\'s own "picture", a file in "referenced" or "renders", one of the "library" files (newest '
                'first; the list holds only the newest, so if the file the user means is not in it, say so rather '
                'than guess a path), one of the "attached_pictures" the user attached in this conversation, or one of '
                'the "avatars" (Clayrune\'s clay figures, a path such as "avatar:baker"); an attached picture or an '
                'avatar is copied into the material library when the change is made. null clears the scene\'s '
                'picture. Leave "picture" out to keep what the scene has. Never a URL or a path on the computer. A '
                'path that is not one of these refuses the whole change.')


def library_listing(limit: int = LIBRARY_LIMIT) -> list[dict]:
    """The newest material-library images and videos as `{title, kind, path}`, at
    most `limit`, newest first. [] when the library is not there."""
    try:
        uploads = _pieces._uploads_root()
        base = uploads.joinpath(*_pieces.LIBRARY_ROOT)
        found: list[tuple[float, str, str, str]] = []
        for kind in ('image', 'video'):
            kdir = base / kind
            if not kdir.is_dir():
                continue
            for f in kdir.rglob('*'):
                try:
                    if not f.is_file() or f.name.startswith('.'):
                        continue
                    if _pieces.asset_kind_for(f.name) != kind:
                        continue
                    found.append((f.stat().st_mtime, f.name, kind, f.resolve().relative_to(uploads).as_posix()))
                except (OSError, ValueError):
                    continue
    except (OSError, PieceError) as e:
        _log(f'[desk] storyboard picture library listing failed: {e}', flush=True)
        return []
    found.sort(key=lambda t: (-t[0], t[3]))
    return [{'title': name, 'kind': kind, 'path': rel} for _, name, kind, rel in found[:limit]]


def attached_pictures(current: Optional[list[dict]], history: Optional[list[dict]] = None) -> list[dict]:
    """The pictures this conversation holds, newest first, as
    `{name, path, file, message, position}`: `path` is the stored name the agent
    uses, `file` the checked real file, `message` 0 for this message and 1, 2, ...
    for the user's earlier messages counting back, `position` the picture's place
    (from 1) among that message's attachments. Two pictures with the same name
    (two "image.png") are told apart by `path`, `message` and `position`.
    `current` is this message's validated attachments (`{name, kind, file}`);
    `history` the saved turns (each user turn's `attachments` rows carry
    `{name, kind, path}`). Every row is checked again by
    `desk_agent_attachments.validate`: a file that is gone, renamed or not one the
    upload route saved is left out."""
    rows: list[tuple[dict, int, int]] = [({'name': a.get('name'), 'path': a.get('file')}, 0, k + 1)
                                         for k, a in enumerate(current or [])
                                         if isinstance(a, dict) and a.get('kind') == 'image']
    back = 0
    for t in reversed(history or []):
        if not isinstance(t, dict) or t.get('role') != 'user':
            continue
        back += 1
        rows.extend(({'name': a.get('name'), 'path': a.get('path')}, back, k + 1)
                    for k, a in enumerate(t.get('attachments') or [])
                    if isinstance(a, dict) and a.get('kind') == 'image')
    out: list[dict] = []
    for row, message, position in rows:
        try:
            checked = _attached.validate([row])
        except PieceError:
            continue
        if not checked or checked[0]['kind'] != 'image':
            continue
        real = Path(checked[0]['file'])
        if all(o['path'] != real.name for o in out):
            out.append({'name': checked[0]['name'], 'path': real.name, 'file': str(real),
                        'message': message, 'position': position})
        if len(out) >= MAX_ATTACHED:
            break
    return out


def current_paths(saved: list[dict], sent: list[Any]) -> list[Optional[str]]:
    """Each sent scene's saved picture path (None: no picture, or not matched)."""
    from mc import desk_story_media as _story_media
    out: list[Optional[str]] = []
    for i, raw in enumerate(sent):
        pic = ((_story_media._saved_for(i, raw, len(sent), saved) or {}).get('picture'))
        out.append(pic.get('path') if isinstance(pic, dict) and isinstance(pic.get('path'), str) else None)
    return out


class Pending:
    """An attachment (or, `avatar`, a Clayrune figure) named as a picture; copied
    into the library by `Pictures.settle`."""

    def __init__(self, name: str, file: str, avatar: bool = False):
        self.name, self.file, self.avatar = name, file, avatar


Picked = Union[dict, Pending, None]


class Pictures:
    """One turn's picture context. `current[i]` is the saved picture path of sent
    scene i+1; `held` the conversation's attachments (`attached_pictures`)."""

    def __init__(self, current: Optional[list[Optional[str]]] = None, held: Optional[list[dict]] = None):
        self.current = list(current or [])
        self.held = list(held or [])
        self._copied: dict[str, dict] = {}

    def saved_path(self, number: Optional[int]) -> Optional[str]:
        if number is None or not 1 <= number <= len(self.current):
            return None
        return self.current[number - 1]

    def resolve(self, value: Any, where: str) -> Picked:
        """The model's `picture` value: None to clear, a library ref
        `{path, kind, title, src}`, or a Pending attachment. PieceError(502) naming
        the path when it is neither a library file nor an attachment held here."""
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise PieceError(f'{where}: "picture" must be a material library path, or null to clear it, '
                             f'so nothing was changed', 502)
        rel = value.strip()
        for a in self.held:
            if rel == a['path']:
                return Pending(a['name'], a['file'])
        parts = rel.replace('\\', '/').split('/')
        root = list(_pieces.LIBRARY_ROOT)
        try:
            if _avatars.claims(rel):
                name, file = _avatars.resolve(rel)
                return Pending(name, file, avatar=True)
            if parts[:len(root)] != root or len(parts) <= len(root) + 1 or parts[len(root)] not in ('image', 'video'):
                raise PieceError('it is not a material library path, a listed avatar or a picture attached in this '
                                 'conversation')
            kind = parts[len(root)]
            real = _media.resolve_asset(rel, kind)
            return _media.asset_out({'path': _pieces._rel_of(real), 'kind': kind, 'title': real.name})
        except PieceError as e:
            raise PieceError(f'{where}: the picture "{rel[:200]}" was refused ({e}), so nothing was changed', 502)

    @staticmethod
    def differs(picked: Picked, old: Optional[str]) -> bool:
        """Whether setting `picked` changes a scene whose saved path is `old`."""
        if isinstance(picked, Pending):
            return True
        if picked is None:
            return old is not None
        return picked.get('path') != old

    def settle(self, picked: Picked) -> Optional[dict]:
        """The ref the page applies. A Pending attachment is copied into the
        library's storyboard folder here, after the change has validated, once per
        turn however many scenes name it."""
        if not isinstance(picked, Pending):
            return picked
        if picked.file in self._copied:
            return dict(self._copied[picked.file])
        if picked.avatar:
            ref = _avatars.copy_into_library(picked.name, picked.file)
            self._copied[picked.file] = ref
            return dict(ref)
        src = Path(picked.file)
        name = picked.name if _pieces.asset_kind_for(picked.name) == 'image' else src.name
        mime = mimetypes.guess_type(src.name)[0] or 'image/png'
        try:
            with open(src, 'rb') as stream:
                ref = _media.save_asset(name, stream, mime)
            self._copied[picked.file] = ref
            return dict(ref)
        except OSError as e:
            raise PieceError(f'the attached picture "{picked.name}" could not be copied into the material library '
                             f'({e}), so nothing was changed', 502)


def summary(set_on: list[int], cleared_on: list[int], numbers: Callable[[list[int]], str]) -> str:
    """'Set the picture on scene 2.' / 'Cleared the pictures on scenes 1 and 3.'"""
    parts = []
    if set_on:
        parts.append(f'Set the {"picture" if len(set_on) == 1 else "pictures"} on {numbers(set_on)}.')
    if cleared_on:
        parts.append(f'Cleared the {"picture" if len(cleared_on) == 1 else "pictures"} on {numbers(cleared_on)}.')
    return ' '.join(parts)
