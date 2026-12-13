"""Desk Studio: the pictures a storyboard agent may pick, and which of them it may open.

Both storyboard chats (the Studio chat, `desk_story_chat`, and the Desk
conversation's storyboard place, `desk_agent_place_story`) show the agent three
lists beside the scenes, and this module builds them the same way for both:

  * "library"            the newest material-library files (`desk_story_change_picture.library_listing`);
  * "avatars"            Clayrune's clay figures (`desk_story_avatars.listing`);
  * "attached_pictures"  the pictures attached in this Desk conversation, this
                         message and earlier ones (`attached_pictures`; the Desk
                         place only, the Studio chat takes no attachments).

An IMAGE in any of them gets a `file`, the exact absolute path the Read tool may
open, and that path joins the turn's exact-file allowlist (`desk_read_guard`
opens those paths and no others). Each path is the server's own: a library row is
resolved again through `desk_storyboard_media.resolve_asset`, an attachment was
re-checked by `desk_agent_attachments.validate`, an avatar is a listed figure.
A library VIDEO is not opened here: cutting frames is `desk_story_media`'s job,
bounded per turn, for the clips the message names and the newest render.
On an engine that cannot open files nothing gets a `file`, and the instruction
says the pictures can be picked but not seen."""
from __future__ import annotations

from typing import Optional

from mc import desk_storyboard as _sb
from mc import desk_storyboard_media as _media
from mc import desk_story_avatars as _avatars
from mc import desk_story_change_picture as _picture
from mc import desk_story_media as _story_media

_READ = ('\nA "library" image, an "avatars" figure or an "attached_pictures" picture with a "file" can be looked at: '
         'open it with the Read tool, using that exact path string. Pictures with the same "name" are different files: '
         'tell them apart by "path", and for an attached picture by "message" (0 is this message, 1 the user\'s '
         'previous message, and so on) and "position" (its place among that message\'s attachments, from 1). Open '
         'one only when the user\'s message or the work needs it, and never describe a picture you did not open.')
_BLIND = ('\nThis engine cannot open files in this chat: the "library", "avatars" and "attached_pictures" pictures can '
          'be set on a scene by their "path", but you cannot see them. Say so rather than guess what is in them.')


def add(block: dict, provider: str, project: Optional[dict], held: Optional[list[dict]] = None) -> tuple[str, list[str]]:
    """Put the lists into `block` (in place) and return (instruction, readable)."""
    blind = bool(_story_media.blind_reason(provider, project))
    readable: list[str] = []

    def viewable(row: dict, file: str) -> dict:
        if not blind:
            row['file'] = file
            readable.append(file)
        return row

    library = []
    for row in _picture.library_listing():
        if row['kind'] == 'image' and not blind:
            try:
                row = viewable(row, str(_media.resolve_asset(row['path'], 'image')))
            except _sb.PieceError:
                pass
        library.append(row)
    block['library'] = library
    avatars = [viewable({'name': a['name'], 'path': a['path']}, a['file']) for a in _avatars.listing()]
    if avatars:
        block['avatars'] = avatars
    if held:
        block['attached_pictures'] = [viewable({k: a[k] for k in ('name', 'path', 'message', 'position')}, a['file'])
                                      for a in held]
    shown = bool(library or avatars or held)
    return (_BLIND if blind else _READ) if shown else '', list(dict.fromkeys(readable))
