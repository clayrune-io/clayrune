"""What releasing a social draft covers (MC-1246).

Release records that a person approved a queue draft, so it must be the draft
they were looking at. The list carries a `release_digest` computed here, the page
paints it onto the Release button and returns it untouched, and the approve route
refuses unless the stored draft still gives the same one. The browser never
computes it, and it is never written to the project record.

Covered: which draft, the text, the platform, the voice, whether it is a reply,
the status (a draft pushed back or rejected since the list was read is not the
one shown), and each attached file's path and content. A queue draft has no
title, link or account field.

The Desk's own release stamp is `mc/desk_release_stamp.py`; this shares its
digest, not its parts, which describe a piece and its version.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
from urllib.parse import quote

from mc import desk_release_stamp as _stamp
from mc.core import _log

NOT_SENT = ('This release did not say which draft you were looking at, so nothing was released. '
            'Read the draft again, then press Release.')
CHANGED = ('This draft changed after the list was loaded, so it was not released. '
           'Read it again, then press Release.')

# path -> ((size, mtime_ns), sha). Only the list reads it; a release hashes again.
_hashes: dict[str, tuple[tuple[int, int], str]] = {}


def _files(item: dict) -> list:
    media = item.get('media') or []
    return media if isinstance(media, list) else [media]


def _real_path(raw) -> str | None:
    """The file behind an attachment, only if it is in a folder the queue allows."""
    from mc.blueprints import project_routes as pr  # late: it imports this module
    if not isinstance(raw, str) or pr._media_violation([raw]) is not None:
        return None
    real = os.path.realpath(raw)
    return real if os.path.isfile(real) else None


def _sha(path: str | None, *, fresh: bool) -> str:
    if path is None:
        return _stamp.UNREADABLE
    try:
        stat = os.stat(path)
        key = (stat.st_size, stat.st_mtime_ns)
        hit = _hashes.get(path)
        if not fresh and hit and hit[0] == key:
            return hit[1]
        digester = hashlib.sha256()
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digester.update(chunk)
    except OSError as e:
        _log(f'[social_release_digest] reading attachment {path!r} failed: {e}', flush=True)
        return _stamp.UNREADABLE
    _hashes[path] = (key, digester.hexdigest())
    return digester.hexdigest()


def _digest(item: dict, shas: list[str]) -> str:
    return _stamp.digest({
        'id': item.get('id'),
        'text': item.get('body') or '',
        'platform': item.get('platform') or '',
        'voice': item.get('voice') or None,
        'reply': not item.get('originated'),
        'status': item.get('status'),
        'media': [[str(raw), sha] for raw, sha in zip(_files(item), shas)],
    })


def of(item: dict) -> str:
    """The digest of a stored draft, reading its files now."""
    return _digest(item, [_sha(_real_path(raw), fresh=True) for raw in _files(item)])


def _listed(item: dict) -> dict:
    """A copy of `item` with what the list has to paint and send back."""
    paths = [_real_path(raw) for raw in _files(item)]
    shas = [_sha(path, fresh=False) for path in paths]
    media = []
    for raw, path, sha in zip(_files(item), paths, shas):
        name = os.path.basename(str(raw).replace('\\', '/'))
        kind = (mimetypes.guess_type(name)[0] or '').split('/')[0]
        media.append({
            'name': name,
            'kind': kind if kind in ('image', 'video') else 'file',
            # `v` makes the browser fetch new bytes when the file is replaced.
            'src': None if sha == _stamp.UNREADABLE
                   else f'/api/serve-file?inline=1&path={quote(str(path), safe="")}&v={sha[:12]}',
        })
    return {**item, 'release_digest': _digest(item, shas), 'release_media': media}


def for_list(queue: list) -> list:
    return [_listed(item) for item in queue]


def refusal(item: dict, data: dict) -> tuple[dict, int] | None:
    """(error body, status) when this release must not happen, else None. Call it
    inside the write that flips the status, so nothing can change in between."""
    sent = data.get('digest')
    if not sent:
        return {'error': NOT_SENT, 'code': 'not_shown'}, 400
    if sent != of(item):
        return {'error': CHANGED, 'code': 'changed_since_shown'}, 409
    return None
