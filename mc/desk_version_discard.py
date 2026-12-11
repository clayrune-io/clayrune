"""Remove one unused draft version from a piece (the inverse of `desk_pieces.add_version`).

Nothing removed a version before: the composer only marks one skipped or archived.
The Desk agent's "attach an account" action needs an exact Undo, so a version that
was only just added, and has never been approved, sent, scheduled or edited into
review, can be taken out again. Anything further along is refused, not removed."""
from __future__ import annotations

from mc import desk, desk_pieces as pieces
from mc.core import now_iso

# A version the agent made is `drafting`. `planned` is where a drafted-and-timed one sits.
DISCARDABLE = ('drafting', 'planned')


def discard_version(piece_id: str, version_id: str, *, expect_account: str | None = None) -> dict:
    """Take `version_id` out of the piece and return the piece in v1 shape.
    `expect_account`: refuse if the version was moved to another account since."""
    with desk._store_lock:
        store = desk._read_store()
        piece = pieces._writable(store, piece_id)
        version = pieces._find_version(piece, version_id)
        if version.get('state') not in DISCARDABLE:
            raise pieces.PieceError(f'this version is {version.get("state")}; it cannot be removed here', 409)
        if version.get('approved') or version.get('receipt'):
            raise pieces.PieceError('this version has been approved or sent; it cannot be removed here', 409)
        if expect_account is not None and version.get('account_id') != expect_account:
            raise pieces.PieceError('this version changed since it was added', 409)
        piece['versions'] = [v for v in piece.get('versions') or [] if v is not version]
        piece['updated_at'] = now_iso()
        desk._write_store(store)
        return pieces.v1_piece(piece)
