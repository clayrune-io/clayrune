"""The Desk v1 piece store (MC-1021 R1-W S4; docs/desk_v1/R1W_WIRING_PLAN.md §2.D/§2.E).

A PIECE is one thing a campaign says (a post, an article, a video, an image);
its VERSIONS are that piece on each account, each with its own state. Before
this module the only pieces in existence were the fixture's `families`.

WHERE IT LIVES: `store['pieces']` inside `data/desk.json`, under the same
`_store_lock` as every other Desk store. That file is a sibling of DATA_DIR,
never a member (the LOAD-BEARING DATA_DIR rule in CLAUDE.md), so a piece is not
a project record and needs no `EXCLUDED_SIDECAR_SUFFIXES` entry.

THE APPROVAL GATE IS NOT IN THE PLAIN PATCH. `update_version` can move a version
between `drafting`, `needs_review`, `planned`, `skipped` and `archived` and
nothing else: it can never write `approved`, `scheduled`, `sending`,
`submitted` or `verified_published`. Those belong to `approve_version` (plan
M19, reached only through the human-only passcode route) and to the publish
tick's `transition_version` (R1-W S7). A body or an account on a version that
already carries an approval cannot be changed behind that approval: the version
has to be sent back to `needs_review` first, which clears the stamp.

ASSETS are references, not copies. A piece carries any number of them, and a
campaign any number of pieces of one kind (Ron, 2026-09-29). An asset's `path`
is stored RELATIVE to `data/uploads/` and is re-checked against that root every
time it is read or attached, so a hand-edited store cannot point
`/api/serve-image` outside it, and moving the data directory moves the assets
with it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from mc import desk as _desk
from mc import desk_autopilot as _autopilot
from mc import desk_manual_task
from mc import desk_piece_names as _names
from mc import desk_schedule_rule as _schedule_rule
from mc import desk_withdrawal
from mc.core import _log, now_iso
from mc.desk_media_formats import MEDIA_FORMAT_ERROR, VIDEO_EXTS

# Wired by server.py (desk_routes.wire(uploads_root=...)): `data/uploads`. None
# means nothing can be attached or listed, never "anywhere".
UPLOADS_ROOT: Path | None = None

PIECE_KINDS = ('post', 'article', 'video', 'image')
# desk-v1-kit.js VERSION_STATES, the labels every surface renders.
VERSION_STATES = (
    'planned', 'drafting', 'needs_review', 'blocked', 'approved', 'scheduled',
    'sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome',
    'not_posted', 'failed', 'held', 'skipped', 'archived',
)
# The ONLY states the plain PATCH may write (plan M18). Everything else is set by
# the human approve route or the publish tick.
WRITABLE_STATES = ('drafting', 'needs_review', 'planned', 'skipped', 'archived')
# Once a version has been handed to a platform nothing about it may be edited,
# and its piece may not be deleted (plan M16: "409 once any version is `sending`
# or later").
SENT_STATES = ('sending', 'submitted', 'verified_published', 'you_reported',
               'unknown_outcome', 'not_posted', 'failed')
# A human approved this exact text for this exact account. Editing either needs
# the approval withdrawn first.
APPROVED_STATES = ('approved', 'scheduled')

ASSET_KINDS = ('image', 'video')
IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.gif', '.webp')
# Per-file caps for an upload (bytes). A video is the big one; an image over
# 25 MB is a mistake, not a screenshot.
MAX_UPLOAD_BYTES = {'image': 25 * 1024 * 1024, 'video': 500 * 1024 * 1024}
LIBRARY_ROOT = ('desk', 'library')       # under UPLOADS_ROOT: <kind>/<folder>/<file>
UPLOAD_FOLDER = 'Uploads'               # where a file picked from the computer lands
STUDIO_FOLDER = 'Studio'                # where a file Studio made lands (no campaign)
STORYBOARD_FOLDER = 'Storyboards'       # image/: pictures uploaded as storyboard scene material
# Library folders whose files are source material, not something the user MADE in
# Studio: they are listed in the library but never in `recent` (Studio's Recent row).
NOT_RECENT_FOLDERS = (STORYBOARD_FOLDER,)

MAX_TITLE = 200
MAX_BODY = 100_000
MAX_CLAIMS = 200
MAX_ASSETS = 50

_CLIENT_ID = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
_SAFE_NAME = re.compile(r'[^A-Za-z0-9._ -]+')


class PieceError(ValueError):
    """A refusal with the HTTP status the route should answer."""

    def __init__(self, message: str, status: int = 400, problems=None, code: str | None = None,
                 campaign_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.problems = list(problems or [])
        # A machine-readable reason a client can act on (a button, a link) without
        # reading `message`. None for the many refusals that only need their text.
        self.code = code
        self.campaign_id = campaign_id


def _uploads_root() -> Path:
    if UPLOADS_ROOT is None:
        raise PieceError('the uploads directory is not wired', 503)
    return Path(UPLOADS_ROOT).resolve()


def asset_kind_for(filename: str) -> str | None:
    ext = os.path.splitext(filename or '')[1].lower()
    if ext in IMAGE_EXTS:
        return 'image'
    if ext in VIDEO_EXTS:
        return 'video'
    # Also accept video formats registered with the host's MIME database.
    # Keep this in the common classifier so upload, attach and library reads
    # agree, including formats outside the explicit native-chooser hints.
    import mimetypes
    mime, _ = mimetypes.guess_type(filename or '')
    # SVG is never media here: /api/serve-file serves data/uploads inline
    # (it sits under a registered project), so an .svg would run script.
    if mime and mime.split('/', 1)[0] in ('image', 'video') and mime != 'image/svg+xml':
        return mime.split('/', 1)[0]
    return None


def _resolve_under_uploads(rel: str) -> Path:
    """`rel` (relative to data/uploads) to a real file path, or PieceError. The
    realpath collapses `..` and symlinks BEFORE the containment check, the same
    order /api/serve-image uses."""
    if not isinstance(rel, str) or not rel.strip():
        raise PieceError('an asset needs a path under data/uploads')
    root = _uploads_root()
    try:
        real = (root / rel).resolve()
    except (OSError, ValueError):
        raise PieceError('that asset path is not valid')
    try:
        real.relative_to(root)
    except ValueError:
        raise PieceError('an asset must live under data/uploads')
    if not real.is_file():
        raise PieceError('that file does not exist under data/uploads', 404)
    return real


def _rel_of(real: Path) -> str:
    return real.relative_to(_uploads_root()).as_posix()


def _src_for(rel: str, kind: str) -> str | None:
    """The URL the browser loads a thumbnail from: /api/serve-image, which serves
    images only, so a video has none (the surfaces draw a blank ▶ tile)."""
    root = UPLOADS_ROOT
    if root is None or kind != 'image':
        return None
    endpoint = '/api/serve-image?path=' if Path(rel).suffix.lower() in IMAGE_EXTS else '/api/serve-file?inline=1&path='
    return endpoint + quote(str(Path(root).resolve() / rel), safe='')


def _play_for(rel: str, kind: str) -> str | None:
    """The URL the library viewer plays a VIDEO from: /api/serve-file inline (ranged,
    so the browser can seek), same uploads allowlist as the thumbnails. Images have
    none: their `src` is the picture."""
    root = UPLOADS_ROOT
    if root is None or kind != 'video':
        return None
    return '/api/serve-file?inline=1&path=' + quote(str(Path(root).resolve() / rel), safe='')


# -- shapes -----------------------------------------------------------------------

def _clean_text(value, limit: int, what: str, *, required: bool = False) -> str:
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise PieceError(f'{what} must be text')
    value = value.strip()
    if required and not value:
        raise PieceError(f'{what} is required')
    if len(value) > limit:
        raise PieceError(f'{what} is too long (max {limit} characters)')
    return value


def _clean_claims(claims) -> list[dict]:
    if claims is None:
        return []
    if not isinstance(claims, list) or len(claims) > MAX_CLAIMS:
        raise PieceError(f'claims must be a list of at most {MAX_CLAIMS}')
    out, seen = [], set()
    for c in claims:
        if not isinstance(c, dict) or not isinstance(c.get('id'), str) or not _CLIENT_ID.match(c['id']):
            raise PieceError('every claim needs an id of 1-80 letters, digits, - or _')
        if c['id'] in seen:
            raise PieceError(f"duplicate claim id {c['id']!r}")
        seen.add(c['id'])
        src = c.get('source')
        if src is not None and not isinstance(src, str):
            raise PieceError('a claim source must be text or null')
        out.append({'id': c['id'], 'text': _clean_text(c.get('text'), 1000, 'claim text'),
                    'source': (src or '').strip() or None})
    return out


def _clean_source(source):
    if source is None:
        return None
    if not isinstance(source, dict) or not isinstance(source.get('kind'), str) or not source['kind'].strip():
        raise PieceError('source must be {"kind": "...", "ref": "..."} or null')
    ref = source.get('ref')
    if ref is not None and not isinstance(ref, str):
        raise PieceError('source ref must be text')
    return {'kind': source['kind'].strip()[:40], 'ref': (ref or '')[:300] or None}


def _clean_word_count(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value > 1_000_000:
        raise PieceError('word_count must be a number between 0 and 1,000,000, or null')
    return int(value)


def _clean_when(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise PieceError('scheduled_at must be an ISO 8601 time or null')
    try:
        _desk._parse_dt(value)
    except ValueError:
        raise PieceError('scheduled_at must be an ISO 8601 time or null')
    return value


def _new_version(account_id: str, *, body: str = '', vid: str | None = None,
                 fmt: str | None = None) -> dict:
    return {
        'id': vid or _desk._new_id('v'), 'account_id': account_id, 'state': 'drafting',
        'body': body, 'revision': 0, 'claims_state': {}, 'scheduled_at': None,
        'slot_id': None, 'approved': None, 'receipt': None, 'failure': None,
        'format': fmt,
    }


def _claim_verdict(piece: dict, ver: dict, claim: dict) -> str:
    """`blocked` while a claim has no source and nobody has accepted or removed
    it for this version; `ok` otherwise. Derived here so every reader agrees."""
    if claim.get('source'):
        return 'ok'
    status = ((ver.get('claims_state') or {}).get(claim['id']) or {}).get('status')
    return 'ok' if status in ('accepted', 'removed', 'edited') else 'blocked'


def v1_piece(piece: dict, accounts: dict | None = None) -> dict:
    """A stored piece in the shape the v1 surfaces read (the fixture's `family`):
    camelCase, a version's account as `channelId`, `scheduled_at` as `publishAt`,
    a receipt's `posted_at` as `publishedAt`, each asset carrying a `src`. A
    fresh dict: nothing the caller does to it reaches the store. A caller listing
    many pieces passes the store's `accounts`; otherwise they are read here."""
    from mc import desk_release_stamp as release_stamp    # lazy: it imports this module
    from mc import desk_send_recovery
    from mc.desk_spend_guard import post_cost
    if accounts is None:
        accounts = _desk._read_store().get('accounts') or {}
    out = {
        'id': piece['id'], 'campaignId': piece.get('campaign_id'), 'projectId': piece.get('project_id'),
        'kind': piece.get('kind'), 'title': piece.get('title') or '',
        'defaultTitle': piece.get('default_title') or None,
        'body': piece.get('body') or '', 'wordCount': piece.get('word_count'),
        'source': piece.get('source'), 'createdAt': piece.get('created_at'),
        'updatedAt': piece.get('updated_at'),
        'archivedAt': (piece.get('archive') or {}).get('at'),
        'assets': [{'id': a['id'], 'kind': a.get('kind'), 'title': a.get('title') or '',
                    **({'provenance': a['provenance']} if a.get('provenance') else {}),
                    **({'studioItem': a['studio_item']} if a.get('studio_item') else {}),
                    'path': a.get('path'), 'src': _src_for(a.get('path') or '', a.get('kind') or ''),
                    'play': _play_for(a.get('path') or '', a.get('kind') or '')}
                   for a in (piece.get('assets') or [])],
        'versions': [],
    }
    if piece.get('draft_status'):
        out['draft'] = {'status': piece['draft_status']}
    if piece.get('planned_at'):
        out['plannedAt'] = piece['planned_at']
    claims = piece.get('claims') or []
    for v in piece.get('versions') or []:
        parts = release_stamp.shown_parts(piece, v, accounts)
        ver = {
            'id': v['id'], 'channelId': v.get('account_id'), 'state': v.get('state'),
            'revision': v.get('revision') or 0, 'body': v.get('body') or '',
            'claimsState': dict(v.get('claims_state') or {}),
            'approved': v.get('approved'), 'failure': v.get('failure'),
            # What an approve request must name, and what X charges to send this text.
            'approvalDigest': release_stamp.digest(parts),
            'mediaKey': release_stamp.digest(parts['media']),     # a file swapped in place keeps its src
            'signInKey': release_stamp.destination_key(parts),
            'xPostPrice': post_cost('x', _effective_body(piece, v)),
        }
        if v.get('format'):
            ver['format'] = v['format']
        task = desk_manual_task.pending(piece, v, accounts, fresh=False)
        if task:
            ver['manual'] = task
        if v.get('deleted'):
            ver['deleted'] = dict(v['deleted'])
        if v.get('not_posted'):
            ver['notPosted'] = dict(v['not_posted'])
        if recovery := desk_send_recovery.public(v):
            ver['recovery'] = recovery
        if v.get('scheduled_at'):
            ver['publishAt'] = v['scheduled_at']
        receipt = v.get('receipt')
        if receipt:
            ver['receipt'] = receipt
            if receipt.get('posted_at'):
                ver['publishedAt'] = receipt['posted_at']
        if claims:
            ver['claims'] = [{'id': c['id'],
                              'text': ((v.get('claims_state') or {}).get(c['id']) or {}).get('revised_text') or c['text'],
                              'original': c['text'], 'source': c.get('source'),
                              'verdict': _claim_verdict(piece, v, c)}
                             for c in claims]
        out['versions'].append(ver)
    return out


# -- store access -----------------------------------------------------------------

def _pieces(store: dict) -> dict:
    return store.setdefault('pieces', {})


def _campaign_of(store: dict, campaign_id) -> dict:
    camp = (store.get('campaigns') or {}).get(campaign_id) if isinstance(campaign_id, str) else None
    if camp is None:
        raise PieceError('campaign not found', 404)
    return camp


def _find(store: dict, piece_id: str) -> dict:
    piece = _pieces(store).get(piece_id)
    if piece is None:
        raise PieceError('piece not found', 404)
    return piece


def _writable(store: dict, piece_id: str) -> dict:
    piece = _find(store, piece_id)
    if piece.get('archive'):
        raise PieceError('restore this archived post before editing it', 409)
    return piece


def _set_version_state(ver: dict, state: str) -> None:
    cur = ver.get('state')
    ver['state'] = state
    if state == 'needs_review' and cur in APPROVED_STATES:
        _autopilot.require_review(ver)
    if state != cur and cur in APPROVED_STATES:
        ver['approved'] = None
        ver['slot_id'] = None


def _find_version(piece: dict, version_id: str) -> dict:
    for v in piece.get('versions') or []:
        if v.get('id') == version_id:
            return v
    raise PieceError('version not found', 404)


def list_pieces(campaign_id: str | None = None) -> list[dict]:
    with _desk._store_lock:
        store = _desk._read_store()
    rows = [p for p in _pieces(store).values()
            if campaign_id is None or p.get('campaign_id') == campaign_id]
    rows.sort(key=lambda p: (p.get('created_at') or '', p['id']))
    accounts = store.get('accounts') or {}
    return [v1_piece(p, accounts) for p in rows]


def get_piece(piece_id: str) -> dict:
    with _desk._store_lock:
        store = _desk._read_store()
    return v1_piece(_find(store, piece_id))


def get_stored_piece(piece_id: str) -> dict:
    """The piece as stored (a copy), with the fields the v1 shape drops: for
    callers that need to read what a version was approved against."""
    with _desk._store_lock:
        store = _desk._read_store()
    return _find(store, piece_id)


def create_piece(campaign_id: str | None, kind: str, title: str = '', *,
                 project_id: str | None = None, piece_id: str | None = None,
                 body=None, word_count=None, source=None, claims=None, planned_at=None, load_project=None) -> dict:
    if kind not in PIECE_KINDS:
        raise PieceError(f'kind must be one of {", ".join(PIECE_KINDS)}')
    if piece_id is not None and not (isinstance(piece_id, str) and _CLIENT_ID.match(piece_id)):
        raise PieceError('piece id must be 1-80 letters, digits, - or _')
    title = _clean_text(title, MAX_TITLE, 'title')
    body = _clean_text(body, MAX_BODY, 'body')
    word_count = _clean_word_count(word_count)
    source = _clean_source(source)
    claims = _clean_claims(claims)
    planned_at = _clean_when(planned_at)
    with _desk._store_lock:
        store = _desk._read_store()
        from mc import desk_piece_campaign
        project_id = desk_piece_campaign.project_for_create(store, campaign_id, project_id, load_project)
        pieces = _pieces(store)
        if piece_id is not None and piece_id in pieces:
            raise PieceError('a piece with that id already exists', 409)
        now = now_iso()
        # An unnamed piece gets Video1, Video2, ... (the server owns the name; see
        # mc/desk_piece_names.py). The old client placeholder `New <kind>` counts as unnamed.
        serial = None
        if _names.is_placeholder(title, kind):
            serial = title = _names.next_serial(pieces, campaign_id, kind, project_id=project_id)
        piece = {
            'id': piece_id or _desk._new_id('piece'), 'campaign_id': campaign_id,
            'project_id': project_id, 'kind': kind, 'title': title,
            'body': body, 'word_count': word_count, 'source': source,
            'assets': [], 'claims': claims, 'versions': [], 'draft_status': None,
            'created_at': now, 'updated_at': now,
        }
        if serial:
            piece['default_title'] = serial
        if planned_at:
            piece['planned_at'] = planned_at
        pieces[piece['id']] = piece
        _desk._write_store(store)
        return v1_piece(piece)


_PIECE_PATCHABLE = ('title', 'body', 'word_count', 'source', 'claims', 'draft_status', 'campaign_id', 'planned_at')
_DRAFT_STATUSES = ('drafting', 'in_review')


def update_piece(piece_id: str, patch: dict, *, person: bool = False) -> dict:
    if not isinstance(patch, dict):
        raise PieceError('body must be a JSON object')
    unknown = sorted(k for k in patch if k not in _PIECE_PATCHABLE)
    if unknown:
        raise PieceError(f'cannot change: {", ".join(unknown)}')
    clean: dict = {}
    if 'title' in patch:
        clean['title'] = _clean_text(patch['title'], MAX_TITLE, 'title', required=True)
    if 'body' in patch:
        clean['body'] = _clean_text(patch['body'], MAX_BODY, 'body')
    if 'word_count' in patch:
        clean['word_count'] = _clean_word_count(patch['word_count'])
    if 'source' in patch:
        clean['source'] = _clean_source(patch['source'])
    if 'planned_at' in patch:
        clean['planned_at'] = _clean_when(patch['planned_at'])
    if 'claims' in patch:
        clean['claims'] = _clean_claims(patch['claims'])
    if 'draft_status' in patch:
        ds = patch['draft_status']
        if ds is not None and ds not in _DRAFT_STATUSES:
            raise PieceError(f'draft_status must be null or one of {", ".join(_DRAFT_STATUSES)}')
        clean['draft_status'] = ds
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        if 'campaign_id' in patch:
            from mc import desk_piece_campaign
            desk_piece_campaign.move(store, piece, patch['campaign_id'])
        # A person's new shared text is saved and withdraws the approvals it changes.
        locking = SENT_STATES if person and 'claims' not in clean else APPROVED_STATES + SENT_STATES
        if ('body' in clean or 'claims' in clean) and any(
                v.get('state') in locking for v in piece.get('versions') or []):
            raise PieceError('a version of this piece is already approved or sent; '
                             'send it back to review before changing the piece text', 409)
        piece.update(clean)
        if clean.get('draft_status') == 'in_review':
            _autopilot.hold_drafts_for_review(piece, store['campaigns'].get(piece.get('campaign_id')))
        if 'body' in clean:
            for ver in piece.get('versions') or []:
                desk_withdrawal.withdraw_changed(piece, ver, store.get('accounts') or {})
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


def _check_delete(piece: dict) -> None:
    sent = [v['id'] for v in piece.get('versions') or [] if v.get('state') in SENT_STATES]
    if sent:
        raise PieceError('this piece has a version that is sending or already sent '
                         f'({", ".join(sent)}); it cannot be deleted', 409)


def _delete_piece_locked(store: dict, piece_id: str) -> bool:
    piece = _pieces(store).get(piece_id)
    if piece is None:
        return False
    _check_delete(piece)
    del _pieces(store)[piece_id]
    store.get('storyboards', {}).pop(f'piece:{piece_id}', None)
    return True


def delete_piece(piece_id: str) -> bool:
    """Existing permanent-delete contract; reversible removal wraps this cascade."""
    with _desk._store_lock:
        store = _desk._read_store()
        if not _delete_piece_locked(store, piece_id):
            return False
        _desk._write_store(store)
        return True


def delete_campaign_pieces(store: dict, campaign_id: str) -> int:
    """Called by `desk.delete_campaign` with the store already held under the lock:
    a deleted campaign must not leave pieces nobody can reach. Never raises."""
    pieces = _pieces(store)
    gone = [pid for pid, p in pieces.items() if p.get('campaign_id') == campaign_id]
    for pid in gone:
        del pieces[pid]
    return len(gone)


# -- versions ---------------------------------------------------------------------

def _known_account(account_id) -> bool:
    if not isinstance(account_id, str) or not account_id:
        return False
    with _desk._store_lock:
        return account_id in (_desk._read_store().get('accounts') or {})


def add_version(piece_id: str, account_id: str, *, body=None, version_id: str | None = None,
                fmt=None) -> dict:
    if version_id is not None and not (isinstance(version_id, str) and _CLIENT_ID.match(version_id)):
        raise PieceError('version id must be 1-80 letters, digits, - or _')
    if not _known_account(account_id):
        raise PieceError('that account is not connected to this workspace')
    body = _clean_text(body, MAX_BODY, 'body')
    if fmt is not None and (not isinstance(fmt, str) or len(fmt) > 20):
        raise PieceError('format must be short text')
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        for v in piece.get('versions') or []:
            if version_id and v['id'] == version_id:
                raise PieceError('a version with that id already exists', 409)
            if v.get('account_id') == account_id and v.get('state') not in ('archived', 'skipped'):
                raise PieceError('this piece is already on that account', 409)
        ver = _new_version(account_id, body=body, vid=version_id, fmt=fmt or None)
        if _autopilot.new_version_needs_review(piece, store['campaigns'].get(piece.get('campaign_id'))):
            _autopilot.require_review(ver)
        piece.setdefault('versions', []).append(ver)
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


_VERSION_PATCHABLE = ('account_id', 'body', 'claims_state', 'revision', 'scheduled_at', 'state', 'format')
REVISION_FROM = ('drafting', 'needs_review', 'held', 'failed', 'planned', 'blocked')
_CLAIM_STATUSES = ('accepted', 'edited', 'removed', 'pending')


def _clean_claims_state(value, piece: dict) -> dict:
    if not isinstance(value, dict):
        raise PieceError('claims_state must be an object keyed by claim id')
    known = {c['id'] for c in piece.get('claims') or []}
    out = {}
    for cid, entry in value.items():
        if cid not in known:
            raise PieceError(f'unknown claim {cid!r}')
        if not isinstance(entry, dict) or entry.get('status') not in _CLAIM_STATUSES:
            raise PieceError(f'claim {cid!r} needs a status of {", ".join(_CLAIM_STATUSES)}')
        rev = entry.get('revised_text')
        if rev is not None and not isinstance(rev, str):
            raise PieceError('revised_text must be text or null')
        n = entry.get('revision', 0)
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise PieceError('a claim revision must be a whole number')
        out[cid] = {'status': entry['status'], 'revised_text': rev, 'revision': n}
    return out


def update_version(piece_id: str, version_id: str, patch: dict, *, human: bool = False, person: bool = False) -> dict:
    if not isinstance(patch, dict):
        raise PieceError('body must be a JSON object')
    unknown = sorted(k for k in patch if k not in _VERSION_PATCHABLE)
    if unknown:
        raise PieceError(f'cannot change: {", ".join(unknown)}')
    state = patch.get('state')
    if 'state' in patch and state not in WRITABLE_STATES:
        # The line this module exists to hold: no PATCH, from anyone, can mark a
        # version approved, scheduled, sending, submitted or published.
        raise PieceError(f'state can only be set to {", ".join(WRITABLE_STATES)} here; '
                         'approval is its own human action', 400)
    clean: dict = {}
    if 'body' in patch:
        clean['body'] = _clean_text(patch['body'], MAX_BODY, 'body')
    if 'scheduled_at' in patch:
        clean['scheduled_at'] = _clean_when(patch['scheduled_at'])
    if 'format' in patch:
        f = patch['format']
        if f is not None and (not isinstance(f, str) or len(f) > 20):
            raise PieceError('format must be short text or null')
        clean['format'] = f or None
    if 'revision' in patch:
        r = patch['revision']
        if isinstance(r, bool) or not isinstance(r, int) or r < 0 or r > 10_000:
            raise PieceError('revision must be a whole number')
        clean['revision'] = r
    if 'account_id' in patch and not _known_account(patch['account_id']):
        raise PieceError('that account is not connected to this workspace')
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        ver = _find_version(piece, version_id)
        cur = ver.get('state')
        if cur in SENT_STATES:
            raise PieceError(f'this version is {cur}; it cannot be changed', 409)
        if 'claims_state' in patch:
            clean['claims_state'] = _clean_claims_state(patch['claims_state'], piece)
        if cur in APPROVED_STATES and state != 'needs_review' and state not in ('skipped', 'archived'):
            locked = [k for k in ('body', 'claims_state', 'account_id', 'format') if k in patch]
            if person:      # their new text or account is saved and withdraws the approval below
                locked = [k for k in locked if k not in ('body', 'account_id')]
            if locked:
                raise PieceError(f'this version is {cur}: send it back to review before changing '
                                 f'its {", ".join(locked)}', 409)
            if 'scheduled_at' in patch:                 # MC-1187 DK2: mc/desk_schedule_rule.py
                _schedule_rule.check_time_change(ver.get('scheduled_at'), clean['scheduled_at'],
                                                 human=human, person=person, error=PieceError)
        if 'account_id' in patch:
            acc = patch['account_id']
            for other in piece.get('versions') or []:
                if other is not ver and other.get('account_id') == acc \
                        and other.get('state') not in ('archived', 'skipped'):
                    raise PieceError('this piece is already on that account', 409)
            clean['account_id'] = acc
        previous_time = ver.get('scheduled_at')
        ver.update(clean)
        if state is not None:
            _set_version_state(ver, state)
            camp = store['campaigns'].get(piece.get('campaign_id'))
            grant = _autopilot.grant(camp) if state == 'needs_review' else None
            if (state in ('skipped', 'archived') or cur in ('skipped', 'archived')
                    or state == 'needs_review' and (ver.get('approved') or grant)):
                _autopilot.require_review(ver)
                ver.update(approved=None, manual=None, slot_id=None)
            if person and grant:
                if cur in ('drafting', 'planned'):
                    _autopilot.hold_drafts_for_review(piece, camp)
                else:
                    _hold_post_for_review(piece, ver)
        if cur in APPROVED_STATES and 'scheduled_at' in clean:
            desk_withdrawal.time_moved(ver, previous_time, person=person)
        if 'body' in clean or 'account_id' in clean:
            desk_withdrawal.withdraw_changed(piece, ver, store.get('accounts') or {})
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


def _hold_post_for_review(piece: dict, requested: dict) -> None:
    """Withdraw every pending release when a person sends shared text back."""
    for version in piece.get('versions') or []:
        if version is not requested and version.get('state') in (*SENT_STATES, 'skipped', 'archived'):
            continue
        _autopilot.require_review(version)
        _set_version_state(version, 'needs_review')
        version.update(approved=None, manual=None, slot_id=None, failure=None)


def hold_for_revision(piece: dict, version: dict) -> None:
    """Reject a stale revision request and persist the withdrawal before dispatch."""
    with _desk._store_lock:
        store = _desk._read_store()
        current = _writable(store, piece['id'])
        draft = _find_version(current, version['id'])
        if (draft != version or draft.get('state') not in REVISION_FROM
                or current.get('updated_at') != piece.get('updated_at')):
            raise PieceError('this version changed: reload it before asking for a revision', 409)
        _hold_post_for_review(current, draft)
        current['updated_at'] = now_iso()
        _desk._write_store(store)


# -- approval and sending (R1-W S7; plan M19 and §4) --------------------------------

# Where a version may be approved from. `failed` re-approves (a human click is the
# retry; plan §2.D). `unknown_outcome` is NOT here: that post may be live, so a
# plain re-approve would double post (see desk_publish.PublishError.maybe_posted).
APPROVABLE_FROM = ('needs_review', 'held', 'failed')

# `transition_version`'s whole vocabulary: target state -> the states it may be
# entered from. The publish tick is the only caller; nothing here is reachable
# from a route, so a client cannot write a send state.
_SEND_TRANSITIONS = {
    'sending': APPROVED_STATES + _autopilot.GRANT_STATES,
    'submitted': ('sending',),
    'verified_published': ('submitted',),
    'failed': ('sending',),
    'unknown_outcome': ('sending',),
    'held': ('approved', 'scheduled'),
    'approved': ('approved', 'scheduled', 'sending'),  # a manual publishing task; or back to be sent again
    'scheduled': ('sending',),                  # not sent, approval kept (`desk_send_recovery`)
    'you_reported': ('approved', 'scheduled', 'submitted', 'unknown_outcome'),
}
_SEND_FIELDS = ('receipt', 'failure', 'manual', 'approved', 'autopilot_files')


def _effective_body(piece: dict, ver: dict) -> str:
    return (ver.get('body') or piece.get('body') or '').strip()


def _body_sha(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


CODE_CHANGED_SINCE_SHOWN = 'changed_since_shown'


def _approval_refusals(store: dict, piece: dict, ver: dict, *, publish_now: bool = False,
                       by_hand: bool = False) -> list[str]:
    """Why this version cannot be approved right now (empty = it can). Every
    reason is listed, not just the first, so one click shows the whole fix list."""
    from mc import desk_accounts  # lazy: desk_accounts imports this module's store
    problems: list[str] = []
    camp = (store.get('campaigns') or {}).get(piece.get('campaign_id'))
    hold = _autopilot.campaign_hold(camp, piece.get('campaign_id'))
    if hold and publish_now:
        raise PieceError(str(hold), 409, code=getattr(hold, 'code', None), campaign_id=piece.get('campaign_id'))
    if hold:
        problems.append(hold)
    acc = (store.get('accounts') or {}).get(ver.get('account_id'))
    if acc is None:
        problems.append('the account this version is for is not in the workspace')
    else:
        # Metadata only: approving must not open a credential (Fenn, 2026-12-11).
        pub = desk_accounts.publish_state(acc, open_entry=False)
        if acc.get('capability') == 'assisted' and not by_hand:
            from mc.desk_assisted_post import ROUTES
            validator = getattr(ROUTES.get(acc.get('platform')), 'validation_errors', None)
            if validator:
                problems.extend(validator(_effective_body(piece, ver), piece.get('assets') or []))
        if not pub['ready'] and not by_hand:
            if publish_now:
                code = 'vault_locked' if pub.get('vault_locked') else 'account_not_ready'
                raise PieceError(pub['reason'], 409, code=code)
            problems.append(f"{acc.get('label') or acc.get('identity') or acc['id']} cannot publish: {pub['reason']}")
        elif not by_hand and acc.get('capability') not in ('manual', 'assisted') and (piece.get('kind') == 'video' or piece.get('assets')):
            # The publisher sends pictures and video only where it can upload them
            # AND the approval can bind them (`desk_media_approval`): each limit
            # is named here, so the person learns it at Approve, not at send.
            # A person posts a manual or assisted account's version, media and all.
            from mc import desk_media_approval
            media = desk_media_approval.refusals(piece, acc, store=store, publish_now=publish_now)
            if media and publish_now:
                raise PieceError(media[0], 409, media, code='edit_media')
            problems.extend(media)
    if not _effective_body(piece, ver):
        if publish_now:
            raise PieceError('Add the text you want to publish.', 409, code='edit_post')
        problems.append('there is no text to publish')
    blocked = [c['id'] for c in piece.get('claims') or [] if _claim_verdict(piece, ver, c) == 'blocked']
    if blocked and not publish_now:
        problems.append(f"{len(blocked)} claim(s) still have no source or decision: {', '.join(blocked[:3])}")
    return problems


def approve_version(piece_id: str, version_id: str, *, scheduled_at: object = ..., by: str = 'human',
                    now: datetime | None = None, shown: str | None = None, publish_now: bool = False,
                    by_hand: bool = False) -> dict:
    """The approval gate (plan M19). The caller (a human-only passcode route) has
    already established that a person asked. Sets `approved` (no schedule: the
    caller sends it now) or `scheduled` (a future time: the tick sends it), and
    stamps what was approved (`desk_release_stamp.shown_parts`: text, account,
    time, campaign, media), so nothing that changed afterwards is sent. Raises
    PieceError(409, problems=[...]) when it cannot. Returns the v1 piece.

    `scheduled_at` left unset uses the version's own scheduled time; an explicit
    None means "now". A time already in the past is refused rather than quietly
    becoming "post immediately".

    `shown` is the digest of what the person was looking at: nothing is stamped
    unless the stored version still has it. Both approve routes require it."""
    from mc import desk_release_stamp as release_stamp
    now = now or datetime.now(timezone.utc)
    when = None
    if scheduled_at is not ...:
        when = _clean_when(scheduled_at)
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        ver = _find_version(piece, version_id)
        acc = (store.get('accounts') or {}).get(ver.get('account_id')) or {}
        immediate = bool(publish_now and shown and by == 'human' and scheduled_at is None)
        if immediate and (not acc or acc.get('preview')):
            raise PieceError('Choose an available publishing account for this version.', 409, code='change_account')
        if by_hand and not immediate:
            raise PieceError('Open this post in the dashboard and choose an available account.', 409, code='edit_post')
        manual_now = immediate and (by_hand or acc.get('capability') in ('manual', 'assisted'))
        publish_now = immediate and not manual_now and acc.get('capability') == 'direct'
        parts = release_stamp.shown_parts(piece, ver, store.get('accounts') or {},
                                          fresh=True)      # hashed once: compared, then stamped
        if shown is not None and release_stamp.digest(parts) != shown:
            raise PieceError('this post changed since you looked: review it again', 409,
                             code=CODE_CHANGED_SINCE_SHOWN)
        cur = ver.get('state')
        if cur not in APPROVABLE_FROM and not ((publish_now or manual_now) and cur == 'scheduled'):
            raise PieceError(f'this version is {cur}: only a version that needs review, is held, or failed '
                             'can be approved', 409)
        if scheduled_at is ...:
            when = ver.get('scheduled_at')
        parsed = None
        if when:
            parsed = _desk._parse_dt(when)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed <= now - timedelta(seconds=60):
                raise PieceError('that scheduled time has already passed: pick a later time, or approve now', 409)
        problems = _approval_refusals(store, piece, ver, publish_now=publish_now or manual_now, by_hand=by_hand)
        if any(sha == release_stamp.UNREADABLE for _, sha in parts['media']):
            if publish_now or manual_now:
                raise PieceError('An attached file cannot be read. Replace it before publishing.', 409, code='edit_media')
            problems.append('an attached file cannot be read: remove it or add it again')
        if problems:
            if manual_now:
                raise PieceError(problems[0], 409, problems, code='edit_post')
            raise PieceError('cannot approve: ' + '; '.join(problems), 409, problems)
        future = parsed is not None and parsed > now
        ver['state'] = 'scheduled' if future else 'approved'
        ver['scheduled_at'] = when if future else None
        ver['approved'] = release_stamp.make_stamp(
            {**parts, 'time': release_stamp.instant(ver['scheduled_at'])}, by=by, at=now_iso())
        if publish_now:
            ver['approved']['publish_now'] = True
        if manual_now:
            ver['approved']['by_hand'] = True
        ver['failure'] = None
        ver['manual'] = (desk_manual_task.build(acc, piece, _effective_body(piece, ver), ver['approved']['at'])
                         if manual_now else None)
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


def transition_version(piece_id: str, version_id: str, *, to: str, expect,
                       now: datetime | None = None, attended: bool = False, **fields) -> dict | None:
    """Compare-and-set one send-state change, the publish tick's only writer.
    Moves a version to `to` only if it is CURRENTLY in `expect` (a state or a
    tuple of them) AND `to` is reachable from there; returns the stored version
    (a copy), or None when it was not in `expect`, so two callers racing for the
    same version cannot both win `sending`. `fields` may set `receipt`,
    `failure`, `manual`, `approved`, `autopilot_files`. Entering `held` clears the approval stamp:
    nothing approved is held, and a stale stamp would read as consent."""
    if to not in _SEND_TRANSITIONS:
        raise PieceError(f'{to!r} is not a send state')
    unknown = sorted(k for k in fields if k not in _SEND_FIELDS)
    if unknown:
        raise PieceError(f'cannot set: {", ".join(unknown)}')
    expect = (expect,) if isinstance(expect, str) else tuple(expect)
    legal = [s for s in expect if s in _SEND_TRANSITIONS[to]]
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _find(store, piece_id)
        ver = _find_version(piece, version_id)
        if ver.get('state') not in legal:
            return None
        if to == 'sending' and ver.get('state') in _autopilot.GRANT_STATES:
            now = now or datetime.now(timezone.utc)
            camp = store['campaigns'].get(piece.get('campaign_id'))
            if not _autopilot.due_for_grant(camp, ver, now):
                return None
            acc = store['accounts'].get(ver.get('account_id'))
            if _autopilot.decide(store, piece, ver, camp, acc, now, attended=attended).reason:
                return None
        elif to == 'you_reported' and ver.get('state') in ('approved', 'scheduled'):
            if not desk_manual_task.pending(piece, ver, store.get('accounts') or {}, fresh=True):
                raise PieceError('This publishing task changed. Review the current post.', 409)
        elif to in ('sending', 'approved', 'scheduled'):
            from mc.desk_release_stamp import stamp_refusal
            unstamped = stamp_refusal(piece, ver, store.get('accounts') or {})
            if unstamped:
                raise PieceError(unstamped, 409)
        ver['state'] = to
        ver.update(fields)
        if to == 'held':
            ver['approved'] = None
            ver['slot_id'] = None
            # A blocked human-approved release cannot subsequently borrow Autopilot.
            _autopilot.require_review(ver)
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return json.loads(json.dumps(ver))


# -- assets -----------------------------------------------------------------------

def _review_media_change(piece: dict) -> None:
    """Before an attachment is added or removed: refused while a version is going
    out; otherwise no version of this post stays approved (ruling I)."""
    if any(v.get('state') in ('sending', 'submitted') for v in piece.get('versions') or []):
        raise PieceError('wait for this post to finish sending before changing its media', 409)
    desk_withdrawal.withdraw_media(piece)


def _asset_title(real: Path, title) -> str:
    t = _clean_text(title, MAX_TITLE, 'title') if title else ''
    return t or real.name


def add_asset(piece_id: str, *, path: str, title=None, asset_id: str | None = None,
              studio_item: str | None = None) -> dict:
    """Attach a file already under data/uploads (an upload this module saved, a
    library file, a generated output). Returns the piece."""
    from mc import desk_project_media as project_media
    if asset_id is not None and not (isinstance(asset_id, str) and _CLIENT_ID.match(asset_id)):
        raise PieceError('asset id must be 1-80 letters, digits, - or _')
    real = _resolve_under_uploads(path)
    kind = asset_kind_for(real.name)
    if kind is None:
        raise PieceError(MEDIA_FORMAT_ERROR)
    rel = _rel_of(real)
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        assets = piece.setdefault('assets', [])
        if studio_item and any(a.get('path') == rel and a.get('studio_item') == studio_item for a in assets):
            return v1_piece(piece)
        if len(assets) >= MAX_ASSETS:
            raise PieceError(f'a piece can carry at most {MAX_ASSETS} assets', 409)
        if asset_id and any(a['id'] == asset_id for a in assets):
            raise PieceError('an asset with that id already exists', 409)
        _review_media_change(piece)
        assets.append(project_media.with_provenance({'id': asset_id or _desk._new_id('asset'), 'kind': kind,
                       'title': _asset_title(real, title), 'path': rel, 'added_at': now_iso(),
                       **({'studio_item': studio_item} if studio_item else {})}))
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


def remove_asset(piece_id: str, asset_id: str) -> dict:
    """Detach an asset. The FILE stays: it is library material another piece may
    use, and deleting user media on an Undo is not what Undo means."""
    with _desk._store_lock:
        store = _desk._read_store()
        piece = _writable(store, piece_id)
        assets = piece.get('assets') or []
        keep = [a for a in assets if a.get('id') != asset_id]
        if len(keep) == len(assets):
            raise PieceError('asset not found', 404)
        _review_media_change(piece)
        piece['assets'] = keep
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
        return v1_piece(piece)


def _write_library_file(filename: str, stream, folder_name: str, *, media_kind: str | None = None) -> tuple[Path, str]:
    """Write `stream` into the material library under `<kind>/<folder_name>/`
    and return `(dest, kind)`. Validates the type and the size while writing,
    and removes the partial file on any failure, so a refused write leaves
    nothing behind."""
    kind = media_kind if media_kind is not None else asset_kind_for(filename)
    if kind not in ('image', 'video'):
        raise PieceError(MEDIA_FORMAT_ERROR)
    stem, ext = os.path.splitext(Path(filename).name)
    if media_kind is not None and asset_kind_for(filename) != kind:
        # A browser-decoded upload may have no useful filename type. Keep it
        # extensionless rather than attach a false container/codec suffix.
        ext = ''
    safe = _SAFE_NAME.sub('_', stem).strip(' ._')[:60] or 'upload'
    folder = _uploads_root().joinpath(*LIBRARY_ROOT, kind, folder_name)
    try:
        folder.resolve().relative_to(_uploads_root().joinpath(*LIBRARY_ROOT, kind))
    except ValueError:
        raise PieceError('the material library folder points outside its root')
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f'{safe}-{uuid.uuid4().hex[:8]}{ext.lower()}'
    cap = MAX_UPLOAD_BYTES[kind]
    written = 0
    try:
        with open(dest, 'wb') as out:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > cap:
                    raise PieceError(f'that {kind} is over the {cap // (1024 * 1024)} MB limit', 413)
                out.write(chunk)
        if written == 0:
            raise PieceError('that file is empty')
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    return dest, kind


def save_upload(piece_id: str, filename: str, stream, *, title=None, asset_id: str | None = None) -> dict:
    """Write an uploaded file into the material library's Uploads folder and
    attach it. Validates the piece, the type and the size BEFORE keeping a byte,
    and removes the file if attaching then fails, so a refused upload leaves
    nothing behind."""
    if asset_kind_for(filename) is None:
        raise PieceError(MEDIA_FORMAT_ERROR)
    with _desk._store_lock:
        _find(_desk._read_store(), piece_id)
    dest, _kind = _write_library_file(filename, stream, UPLOAD_FOLDER)
    try:
        return add_asset(piece_id, path=_rel_of(dest.resolve()), title=title or Path(filename).name,
                         asset_id=asset_id)
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise


def save_to_library(filename: str, stream, *, title=None) -> dict:
    """Studio's save (MC-1024): write a file Studio made into the material
    library's Studio folder, attached to NO piece and no campaign. Returns the
    library item `{id, kind, title, path, src}`, the same shape `materials()`
    lists, so a What source picker can offer it at once."""
    dest, kind = _write_library_file(filename, stream, STUDIO_FOLDER)
    real = dest.resolve()
    rel = _rel_of(real)
    return {'id': rel, 'kind': kind, 'title': _asset_title(real, title), 'path': rel, 'src': _src_for(rel, kind)}


# -- materials (plan M22) ----------------------------------------------------------

def _library_items(kind: str, folder: Path, rel_root: Path) -> list[dict]:
    import mimetypes
    items = []
    try:
        files = [f for f in folder.iterdir() if f.is_file() and (
            asset_kind_for(f.name) == kind or
            # extensionless browser-decoded uploads (save_asset), not OS junk
            (not f.suffix and not f.name.startswith('.')))]
    except OSError as e:
        _log(f'[desk] material folder unreadable {folder.name}: {e}', flush=True)
        return items
    files.sort(key=lambda f: (-f.stat().st_mtime, f.name))
    for f in files:
        rel = f.resolve().relative_to(rel_root).as_posix()
        item = {'id': rel, 'kind': kind, 'title': f.name, 'path': rel, 'src': _src_for(rel, kind),
                'mtime': f.stat().st_mtime}
        if kind == 'video':
            item['play'] = _play_for(rel, kind)
        items.append(item)
    return items


def materials(campaign_id: str | None = None) -> dict:
    """`{library:{video[],image[]}, projects[], articles[], online:{video[],image[]}, recent[]}`.

    LIBRARY: every folder under `data/uploads/desk/library/<video|image>/` is a
    folder, each file in it an `items[]` entry (so the UI can offer the FILES, not
    just the folder). `articles`: article pieces in the Desk, other than the
    campaign being worked on, as something an article piece can point at. `online`
    stays empty: no drive connector exists, and an empty list is the honest
    answer, not a stand-in. `recent`: the newest library files, for Studio's Recent
    list, minus the folders in NOT_RECENT_FOLDERS (scene pictures uploaded into a
    storyboard are material, not something made). The exclusion happens before the
    newest-8 cut, so material cannot crowd out what was made."""
    from mc import desk_project_media as project_media
    root = _uploads_root() if UPLOADS_ROOT is not None else None
    library: dict = {'video': [], 'image': []}
    recent: list[tuple[float, dict]] = []
    if root is not None:
        base = root.joinpath(*LIBRARY_ROOT)
        for kind in ('video', 'image'):
            kdir = base / kind
            try:
                folders = project_media.library_folders(kdir) if kdir.is_dir() else []
            except OSError as e:
                _log(f'[desk] material library unreadable ({kind}): {e}', flush=True)
                folders = []
            for d in folders:
                items = _library_items(kind, d, root)
                library[kind].append({
                    'id': f'{kind}:{d.relative_to(kdir).as_posix()}', 'title': d.relative_to(kdir).as_posix(), 'files': len(items),
                    'thumb': next((i['src'] for i in items if i['src']), None), 'items': items})
                if d.name in NOT_RECENT_FOLDERS:
                    continue
                for i in items:
                    try:
                        recent.append(((root / i['path']).stat().st_mtime,
                                       {'id': i['id'], 'kind': kind, 'title': i['title']}))
                    except OSError:
                        pass
    project_media.decorate_library(library)
    from mc import desk_library_folders
    desk_library_folders.decorate_materials(library)
    recent.sort(key=lambda t: -t[0])
    with _desk._store_lock:
        store = _desk._read_store()
    articles = [{'id': p['id'], 'title': p.get('title') or '', 'words': p.get('word_count') or 0,
                 'projectId': p.get('project_id')}
                for p in sorted(_pieces(store).values(), key=lambda p: (p.get('created_at') or '', p['id']))
                if p.get('kind') == 'article' and p.get('campaign_id') != campaign_id]
    from mc import desk_article_media
    return {'library': desk_article_media.decorate(library), 'articles': articles, 'online': {'video': [], 'image': []},
            'recent': [r for _, r in recent[:8]], 'projects': project_media.grouped()}
