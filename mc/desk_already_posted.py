"""Find previously sent versions in the supplied Desk store."""
from __future__ import annotations

from datetime import datetime
from typing import NamedTuple


# Keep these states and the matching order in step with desk-v1-already-posted.js.
DONE = ('verified_published', 'you_reported')
MAYBE = ('sending', 'submitted', 'unknown_outcome')
# JavaScript String.trim() whitespace, including the byte order mark.
_TRIM = (
    '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a'
    '\u2028\u2029\u202f\u205f\u3000\ufeff'
)


class Match(NamedTuple):
    version: dict
    what: str
    sure: bool


def _videos(piece: dict) -> set[str]:
    return {asset['path'] for asset in piece.get('assets') or []
            if asset.get('kind') == 'video' and asset.get('path')}


def find(store: dict, piece: dict, version: dict) -> Match | None:
    """Prefer confirmed matches, then the latest receipt, across all campaigns."""
    account_id = version.get('account_id')
    if not account_id:
        return None
    videos = _videos(piece)
    text = (version.get('body') or piece.get('body') or '').strip(_TRIM)
    best = None
    best_rank = None
    # Match the workspace order for ties. An archived piece keeps its sent versions.
    history = sorted((store.get('pieces') or {}).values(),
                     key=lambda other: (other.get('created_at') or '', other['id']))
    for other in history:
        same_video = bool(videos and videos.intersection(_videos(other)))
        for sent in other.get('versions') or []:
            state = sent.get('state')
            if (sent['id'] == version['id'] or sent.get('account_id') != account_id
                    or sent.get('deleted') or state not in DONE + MAYBE):
                continue
            receipt = sent.get('receipt') or {}
            sent_text = receipt.get('body') or sent.get('body') or other.get('body') or ''
            if same_video:
                what = 'video'
            elif text and sent_text.strip(_TRIM) == text:
                what = 'text'
            else:
                continue
            rank = (state in DONE, receipt.get('posted_at') or '')
            if best_rank is None or rank > best_rank:
                best = Match(sent, what, rank[0])
                best_rank = rank
    return best


def message(hit: Match, account: dict) -> str:
    name = account.get('label') or account.get('identity') or 'this account'
    if not hit.sure:
        return f'This {hit.what} may already be on {name}. Check the account first.'
    posted_at = (hit.version.get('receipt') or {}).get('posted_at') or ''
    try:
        # Receipts are in UTC. Show the local day, as the Desk warning does.
        posted = datetime.fromisoformat(posted_at.replace('Z', '+00:00')).astimezone()
    except (ValueError, OSError, OverflowError):
        day = ''
    else:
        day = f' on {posted:%b} {posted.day}'
    return f'This {hit.what} was already posted to {name}{day}.'
