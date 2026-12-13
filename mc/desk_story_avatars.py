"""Desk Studio: Clayrune's clay figures as pictures the storyboard agent can look at and pick.

The figures are the `assets/avatars/<name>.webp` files `GET /api/avatars` lists
(`mc/characters.py` `AVATARS_DIR` / `list_figures`). The storyboard agent is shown
them as `{"name", "path": "avatar:<name>"}` rows (plus `file`, the exact file the
Read tool may open, when the engine can open files), and may set one as a scene's
picture by that `path`.

ONLY a name in the listing is accepted: `resolve` checks the name against
`list_figures()` and the file's real path against the figures folder, so
`avatar:../x`, `avatar:C:/...`, a name with a dot or a slash, or a file that is not
one of the figures is refused. Nothing else in that folder, or outside it, is
reachable from here.

A picked figure is copied into the material library's storyboard folder (the same
writer the attachments use, `desk_storyboard_media.save_asset`) by
`desk_story_change_picture.Pictures.settle`, only after the whole change has
validated. It is written as a PNG: `desk_engines._read_asset` accepts webp, but the
vendors behind the render engines are not all documented to take webp as a first
frame, while every one of them takes PNG (alpha is kept)."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from mc import characters as _chars
from mc import desk_storyboard as _sb
from mc.core import _log

PieceError = _sb.PieceError

PREFIX = 'avatar:'


def _folder() -> Optional[Path]:
    return Path(_chars.AVATARS_DIR).resolve() if _chars.AVATARS_DIR else None


def _file_of(name: str) -> Optional[Path]:
    """The figure file of a listed name, realpath-checked to sit in the figures folder."""
    folder = _folder()
    if folder is None or not isinstance(name, str) or name not in _chars.list_figures():
        return None
    try:
        real = (folder / f'{name}.webp').resolve(strict=True)
    except (OSError, ValueError):
        return None
    return real if real.parent == folder and real.is_file() else None


def listing() -> list[dict]:
    """Every figure as `{name, path, file}` (`file`: the absolute path). [] when the
    folder is not wired or empty. Never raises."""
    out: list[dict] = []
    try:
        for name in _chars.list_figures():
            real = _file_of(name)
            if real is not None:
                out.append({'name': name, 'path': PREFIX + name, 'file': str(real)})
    except Exception as e:  # a listing problem must not stop the turn
        _log(f'[desk] storyboard avatar listing failed: {e}', flush=True)
        return []
    return out


def claims(value: str) -> bool:
    return value.startswith(PREFIX)


def resolve(value: str) -> tuple[str, str]:
    """`avatar:<name>` -> (name, file). PieceError (no status: the caller words the
    refusal) for anything that is not a listed figure."""
    name = value[len(PREFIX):]
    real = _file_of(name)
    if real is None:
        raise PieceError('it is not one of the listed Clayrune avatars')
    return name, str(real)


def copy_into_library(name: str, file: str) -> dict:
    """Write the figure into the library's storyboard folder as PNG and return the
    scene ref. PieceError(502) when it cannot be read or written."""
    from PIL import Image
    from mc import desk_storyboard_media as _media
    try:
        with Image.open(file) as im:
            buf = io.BytesIO()
            im.save(buf, format='PNG')
    except (OSError, ValueError) as e:
        raise PieceError(f'the avatar "{name}" could not be converted for the material library ({e}), '
                         f'so nothing was changed', 502)
    buf.seek(0)
    return _media.save_asset(f'{name}.png', buf, 'image/png')
