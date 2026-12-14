"""Resume only the immediate post named at the human's X reconnect prompt."""
from __future__ import annotations

from mc import desk, desk_pieces as pieces, desk_release_stamp as stamps, desk_tick
from mc.core import _log, now_iso


def _failed(store: dict, account_id: str, release: dict) -> tuple[dict, dict]:
    piece = pieces._writable(store, release['piece_id'])
    version = pieces._find_version(piece, release['version_id'])
    stamp = version.get('approved') or {}
    account = store['accounts'].get(account_id) or {}
    if (account.get('platform') != 'x' or account.get('capability') != 'direct'
            or version.get('account_id') != account_id or version.get('deleted')
            or version.get('state') != 'failed' or version.get('receipt')
            or (version.get('failure') or {}).get('code') != 'reconnect'
            or (version.get('failure') or {}).get('at') != release['failed_at']
            or stamp.get('publish_now') is not True or stamp.get('digest') != release['digest']):
        raise pieces.PieceError('This release has changed. Open the current post to continue.', 409)
    if reason := stamps.stamp_refusal(piece, version, store['accounts']):
        raise pieces.PieceError(f'{reason}. Review the current post.', 409)
    return piece, version


def bind(account_id: str, release: object) -> dict:
    keys = ('piece_id', 'version_id', 'failed_at', 'digest')
    if not isinstance(release, dict) or not all(isinstance(release.get(k), str) and release[k] for k in keys):
        raise pieces.PieceError('Reconnect must name the failed release.', 400)
    with desk._store_lock:
        piece, _ = _failed(desk._read_store(), account_id, release)
    return {**{k: release[k] for k in keys}, 'needs_media': bool(piece.get('assets'))}


def resume(account_id: str, release: dict) -> None:
    # A repeated callback cannot claim a different failure. A crash after
    # rearming follows the interrupted-now rule. Keep the original stamp.
    with desk_tick._send_lock:
        with desk._store_lock:
            store = desk._read_store()
            piece, version = _failed(store, account_id, release)
            version.update(state='approved', failure=None)
            piece['updated_at'] = now_iso()
            desk._write_store(store)
        desk_tick._process(piece['id'], version['id'], attended=True, now=desk_tick._now(), publish_now=True)


def resume_after_signin(flow: dict, account_id: str, release: dict) -> None:
    """`resume` for the sign-in callback: the sign-in is already saved, so a publish that
    cannot start is reported on the flow the card polls, never raised."""
    try:
        resume(account_id, release)
    except pieces.PieceError as e:
        flow['card_signin']['message'] = f'Sign-in saved. {e}'
    except Exception as e:
        _log(f'[desk_reconnect] resuming the selected release failed: {type(e).__name__}', flush=True)
        flow['card_signin']['message'] = 'Sign-in saved. Open the post to check its publishing status.'
