"""What every action shares: the turn's context and the reads that fence it in."""
from __future__ import annotations

from dataclasses import dataclass, field

from mc import desk
from mc.desk_pieces import APPROVED_STATES, SENT_STATES, PieceError


@dataclass
class Ctx:
    """One turn's limits. The ids are the ones the agent was shown in its payload
    (plus any it made earlier in the same turn): an action cannot name anything else."""
    project_id: str
    place: dict
    pieces: set = field(default_factory=set)
    accounts: set = field(default_factory=set)
    campaigns: set = field(default_factory=set)
    library: set = field(default_factory=set)
    alias: dict = field(default_factory=dict)     # "as" name given earlier this turn -> real id

    @classmethod
    def from_payload(cls, project_id: str, place: dict | None, payload: dict) -> 'Ctx':
        ids = lambda key: {r['id'] for r in payload.get(key) or [] if isinstance(r, dict) and isinstance(r.get('id'), str)}
        return cls(project_id=project_id, place=place or {}, pieces=ids('pieces'), accounts=ids('accounts'),
                   campaigns=ids('campaigns'),
                   library={r['path'] for r in payload.get('library') or []
                            if isinstance(r, dict) and isinstance(r.get('path'), str)})

    def name(self, raw) -> str | None:
        """An id as the agent wrote it: a real one, or an alias made earlier this turn."""
        if not isinstance(raw, str) or not raw:
            return None
        return self.alias.get(raw, raw)

    def remember(self, alias, real: str, *, piece: bool, campaign: bool = False) -> None:
        if piece:
            self.pieces.add(real)
        if campaign:
            self.campaigns.add(real)
        if isinstance(alias, str) and alias and alias not in self.alias:
            self.alias[alias] = real


def text(args: dict, key: str, *, required: bool = True) -> str | None:
    value = args.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise PieceError(f'"{key}" must be text')
    return value


def read_piece(ctx: Ctx, raw_id) -> dict:
    """The stored piece, if the agent was shown it and it belongs to this project."""
    pid = ctx.name(raw_id)
    if pid is None:
        raise PieceError('a piece id is needed')
    if pid not in ctx.pieces:
        raise PieceError(f'piece {pid} is not one you were shown; ask me to look it up on the page first', 404)
    with desk._store_lock:
        store = desk._read_store()
    piece = (store.get('pieces') or {}).get(pid)
    if piece is None:
        raise PieceError('piece not found', 404)
    campaign = (store.get('campaigns') or {}).get(piece.get('campaign_id')) or {}
    if ctx.project_id not in (piece.get('project_id'), campaign.get('project_id')):
        raise PieceError('piece not found on this project', 404)
    return piece


def read_campaign(ctx: Ctx, raw_id) -> dict:
    cid = ctx.name(raw_id)
    if cid is None or cid not in ctx.campaigns:
        raise PieceError('that campaign is not one you were shown', 404)
    with desk._store_lock:
        camp = (desk._read_store().get('campaigns') or {}).get(cid)
    if camp is None or camp.get('project_id') != ctx.project_id:
        raise PieceError('campaign not found on this project', 404)
    return camp


def version_of(piece: dict, raw_id) -> dict:
    for v in piece.get('versions') or []:
        if v.get('id') == raw_id:
            return v
    raise PieceError('version not found on that piece', 404)


def refuse_locked(piece: dict) -> None:
    """4.5: a post that is approved, scheduled or on its way out is the person's.
    The reply tells them how to take it back; the agent never does."""
    states = {v.get('state') for v in piece.get('versions') or []}
    if states & set(SENT_STATES):
        raise PieceError('this post is sending or already sent, so I cannot change it', 409)
    if states & set(APPROVED_STATES):
        raise PieceError('this post is approved or scheduled. Send it back to review yourself '
                         'if you want it changed, then ask me again', 409)


def refuse_open_in_editor(ctx: Ctx, piece: dict) -> None:
    """2.6: the post open in the composer is changed through `edit` (the person saves),
    never by a write that would race the text they are typing."""
    if ctx.place.get('surface') == 'composer' and ctx.place.get('piece_id') == piece['id']:
        raise PieceError('this post is open in the editor: I fill its fields there for you to save, '
                         'rather than saving over what you are typing', 409)


def stamp(piece_id: str) -> str | None:
    """The piece's `updated_at` now, kept on a receipt as a second 'changed since' check."""
    with desk._store_lock:
        piece = (desk._read_store().get('pieces') or {}).get(piece_id)
    return (piece or {}).get('updated_at')


def target_ref(target: dict) -> tuple[str, str | None]:
    """The record a receipt is about: ('piece_id', id) or, for a campaign action, ('campaign_id', id)."""
    if target.get('piece_id'):
        return 'piece_id', target['piece_id']
    return 'campaign_id', target.get('campaign_id')


def target_stamp(key: str, ref: str | None) -> str | None:
    """`stamp` for either kind of record `target_ref` names."""
    if not ref:
        return None
    if key == 'piece_id':
        return stamp(ref)
    with desk._store_lock:
        camp = (desk._read_store().get('campaigns') or {}).get(ref)
    return (camp or {}).get('updated_at')


def title_of(piece: dict) -> str:
    return str(piece.get('title') or piece.get('default_title') or 'Untitled')[:80]


def future_time(raw, what: str = 'a time') -> str | None:
    """An ISO 8601 time with an offset that has not passed; None clears the time."""
    from datetime import datetime, timezone
    if raw is None or raw == '':
        return None
    if not isinstance(raw, str):
        raise PieceError(f'{what} must be an ISO 8601 time with an offset')
    try:
        at = desk._parse_dt(raw)
    except ValueError:
        raise PieceError(f'{what} must be an ISO 8601 time with an offset')
    if at.tzinfo is None:
        raise PieceError(f'{what} had no time zone offset')
    if at <= datetime.now(timezone.utc):
        raise PieceError(f'{what} is in the past')
    return raw


def reload(piece_id: str) -> dict:
    """The stored piece as it is now (an undo reads this, never the receipt)."""
    with desk._store_lock:
        piece = (desk._read_store().get('pieces') or {}).get(piece_id)
    if piece is None:
        raise PieceError('that post is gone', 404)
    return piece


MAX_KEEP = 20_000   # the longest text an action writes or replaces; a receipt keeps it for Undo


def short_text(value, what: str) -> str:
    if not isinstance(value, str):
        raise PieceError(f'{what} must be text')
    if len(value) > MAX_KEEP:
        raise PieceError(f'{what} is too long for me to change and still undo ({len(value)} characters)')
    return value


def changed_since(what: str) -> PieceError:
    return PieceError(f'{what} has changed since I did that, so I left it alone', 409)
