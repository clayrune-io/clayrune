"""The newest media-library files, for the Desk agent's picture of a project.

Reads the library folders only. It must not take the Desk store lock: the callers
build the agent context while holding it, and `desk_pieces.materials()` takes it
again (a plain Lock), which hung every Desk chat turn."""
from __future__ import annotations

from mc import desk_pieces as _pieces
from mc import desk_project_media as _media
from mc.core import _log


def newest(limit: int, title_chars: int) -> list[dict]:
    """`[{path, title, kind}]`, newest first, at most `limit`. Unreadable: an empty
    list, logged; an `attach_media` action then refuses every path."""
    try:
        if _pieces.UPLOADS_ROOT is None:
            return []
        root = _pieces._uploads_root()
        base = root.joinpath(*_pieces.LIBRARY_ROOT)
        found: list[tuple[float, dict]] = []
        for kind in ('video', 'image'):
            kdir = base / kind
            for folder in _media.library_folders(kdir) if kdir.is_dir() else []:
                if folder.name in _pieces.NOT_RECENT_FOLDERS:
                    continue
                for item in _pieces._library_items(kind, folder, root):
                    found.append((item.get('mtime') or 0, {'path': item['path'], 'kind': kind,
                                                           'title': (item.get('title') or '')[:title_chars]}))
        found.sort(key=lambda t: -t[0])
        return [row for _, row in found[:limit]]
    except Exception as e:
        _log(f'[desk] agent context could not read the media library: {e}', flush=True)
        return []
