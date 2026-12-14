"""The handoff a person opens to publish an approved Desk version themselves."""
from urllib.parse import quote


def build(acc: dict, piece: dict, body: str, created_at: str) -> dict:
    platform = acc.get('platform')
    label = acc.get('label') or acc.get('identity') or acc['id']
    share = f'https://x.com/intent/post?text={quote(body)}' if platform == 'x' else None
    return {'title': f'Post "{piece.get("title") or "this piece"}" on {label}',
            'platform': platform, 'account_id': acc['id'], 'copy_text': body,
            'share_url': share, 'created_at': created_at}


def pending(piece: dict, ver: dict, accounts: dict, *, fresh: bool) -> dict | None:
    """A scheduled handoff exists from approval, including on older stores.

    A read never writes the store or contacts a publisher. Reporting completion
    checks the same stamp again with fresh attachment hashes.
    """
    from mc import desk_pieces, desk_release_stamp
    acc = accounts.get(ver.get('account_id'))
    if (ver.get('state') not in desk_pieces.APPROVED_STATES or ver.get('deleted')
            or piece.get('archive') or not acc):
        return None
    if acc.get('capability') not in ('manual', 'assisted') and not (ver.get('approved') or {}).get('by_hand'):
        return None
    if not ver.get('manual') and ver.get('state') != 'scheduled':
        return None
    if desk_release_stamp.stamp_refusal(piece, ver, accounts, fresh=fresh):
        return None
    return ver.get('manual') or build(acc, piece, desk_pieces._effective_body(piece, ver), ver['approved'].get('at'))
