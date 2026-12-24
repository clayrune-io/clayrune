"""Pictures and video on an Autopilot send (MC-1301 unit 3).

`desk_autopilot` asks `refusal()` whether a version's files may go out under the
campaign grant. Nothing here grants, approves or sends. The account limits, the
"Pictures and video" permission and the video-post rule are the ones Approve
already applies (`desk_media_approval`), and the upload is the one a
person-approved post uses (`desk_publish_media`).

## The grant says whether it covers files

A grant written by Activate carries `approved.autopilot.files`, a map of
piece id -> [[asset id, SHA-256], ...] for every post that was already waiting and
was included. A grant without that key was switched on when Autopilot sent text
only: it sends no file until a person switches it off and on again. A post in the
map goes out only with exactly those files, in that order. A post drafted after
activation is not in the map; the grant covers its files as it covers its text.

## A release pins its files

When the tick releases a version it records `version.autopilot_files`
(`release_binding`). The publisher refuses unless the attached files still are
those (`release_source`), then hashes every byte it uploads against them, as it
does for a per-post approval. A version is never sent with fewer files, other
files or none.
"""
from __future__ import annotations

from pathlib import Path

from mc import desk_release_stamp as _stamp

_APPROVE = 'Then approve this post.'
TEXT_ONLY_GRANT = ('Autopilot was switched on when it only sent text. Turn it off and on again '
                   'to include pictures and video, or approve this post yourself.')
CHANGED = ('The pictures or video on this post changed after Autopilot was switched on. '
           'Check the post and approve it yourself.')
CHANGED_AFTER_RELEASE = ('The pictures or video on this post changed while it was being sent. '
                         'Check the post and approve it again.')


def _refuse(message: str, code: str):
    from mc.desk_autopilot import Refusal      # lazy: desk_autopilot imports this module
    return Refusal(message, code)


def file_list(piece: dict, *, fresh: bool = True) -> list[list]:
    """[[asset id, SHA-256]] in order: what a per-post approval records."""
    return [[a.get('id'), _stamp._file_sha(a.get('path'), fresh)] for a in piece.get('assets') or []]


def _name(asset: dict) -> str:
    return str(asset.get('title') or Path(str(asset.get('path') or 'file')).name)


def describe(piece: dict) -> list[dict]:
    """Name and kind of each attached file, for the screens that say what goes out."""
    from mc import desk_pieces as pieces
    return [{'name': _name(a), 'kind': pieces.asset_kind_for(a.get('path') or '') or a.get('kind')}
            for a in piece.get('assets') or []]


def at_activation(store: dict, campaign_id: str, included_version_ids) -> dict:
    """The `files` record of a new grant: the files on every included waiting post."""
    included = set(included_version_ids)
    return {pid: file_list(piece) for pid, piece in (store.get('pieces') or {}).items()
            if piece.get('campaign_id') == campaign_id and not piece.get('archive')
            and any(v.get('id') in included for v in piece.get('versions') or [])}


def refusal(store: dict, piece: dict, approved: dict, acc: dict) -> str | None:
    """Why the grant cannot send this post's files (or, for a post that had files
    when it was switched on, cannot send it without them). None when it can.
    The caller has already refused manual and assisted accounts."""
    mark = approved['autopilot']
    recorded = mark.get('files')
    bound = (recorded or {}).get(piece.get('id')) if isinstance(recorded, dict) else None
    assets = piece.get('assets') or []
    if not assets and piece.get('kind') != 'video' and not bound:
        return None
    from mc import desk_media_approval as approval, desk_media_consent as consent
    platform = acc.get('platform')
    label = str(acc.get('label') or acc.get('identity') or acc.get('id'))
    if acc.get('capability') != 'direct' or platform not in approval.PLATFORMS:
        return _refuse(f'Autopilot cannot send pictures or video to {label}. Approve this post yourself.',
                       'unsupported_media')
    if not isinstance(recorded, dict):
        return _refuse(TEXT_ONLY_GRANT, 'activation_text_only')
    current = file_list(piece, fresh=False)
    for asset, (_, sha) in zip(assets, current):
        if sha == _stamp.UNREADABLE:
            return _refuse(f'"{_name(asset)}" cannot be read. Attach the file again. {_APPROVE}',
                           'media_unreadable')
    if bound is not None and bound != current:
        return _refuse(CHANGED, 'media_changed')
    if assets and (denied := consent.refusal(acc.get('id'), platform, label, store=store)):
        return _refuse(f'{denied}. {_APPROVE}', 'media_permission')
    if problems := approval.refusals(piece, acc, store=store):
        text = problems[0].rstrip('.')
        return _refuse(f'{text[:1].upper()}{text[1:]}. {_APPROVE}', 'media_refused')
    return None


def release_binding(piece: dict, approved: dict) -> dict:
    """What `version.autopilot_files` records when the tick releases a version."""
    return {'activation': approved['at'], 'media': file_list(piece)}


def release_source(piece: dict, version: dict, approved: dict) -> dict:
    """The version as `desk_publish_media.plan` reads it for an Autopilot send:
    the released files stand where a per-post stamp's files would. Raises
    `MediaUploadError` unless the attached files are exactly the released ones."""
    from mc.desk_publish_media import MediaUploadError
    released = version.get('autopilot_files')
    media = (released.get('media') if isinstance(released, dict)
             and released.get('activation') == approved.get('at') else None)
    current = file_list(piece)
    at_start = (approved['autopilot'].get('files') or {}).get(piece.get('id'))
    unreadable = any(sha == _stamp.UNREADABLE for _, sha in current)
    if (unreadable or current != (media or []) or (current and media is None)
            or (at_start is not None and at_start != current)):
        raise MediaUploadError(CHANGED_AFTER_RELEASE)
    return {**version, 'approved': {'shown': {'media': current}}}
