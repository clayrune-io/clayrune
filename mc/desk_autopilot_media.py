"""Pictures and video on an Autopilot send (MC-1301 unit 3).

`desk_autopilot` asks `refusal()` whether a version's files may go out under the
campaign grant. Nothing here grants, approves or sends. The account limits and
the video-post rule are the ones Approve already applies (`desk_media_approval`),
and the upload is the one a person-approved post uses (`desk_publish_media`).

## Every file has been agreed to, by content

A file goes out only if a person already agreed to that exact content for this
campaign (`desk_autopilot_agreed`). Anything new waits for one approval. And
"Pictures and video" must have been saved for the account: the pass an account
with no Permissions record gets at Approve does not extend to a send nobody
watches.

## The grant says whether it covers files

A grant written by Activate carries `approved.autopilot.files`, a map of
piece id -> [[asset id, SHA-256], ...] for every post that was already waiting and
was included. A grant without that key was switched on when Autopilot sent text
only: it sends no file until a person switches it off and on again. A post in the
map goes out only with exactly those files, in that order. A post drafted after
activation is not in the map: its files must be agreed content (above).

## A release pins its files

When the tick releases a version it records `version.autopilot_files`
(`release_binding`). The publisher refuses unless the attached files still are
those and are still agreed (`release_source`), then hashes every byte it uploads
against them, as it does for a per-post approval. A version is never sent with
fewer files, other files or none.
"""
from __future__ import annotations

from pathlib import Path

from mc import desk_autopilot_agreed as _agreed
from mc import desk_release_stamp as _stamp

_APPROVE = 'Then approve this post.'
TEXT_ONLY_GRANT = ('Autopilot was switched on when it only sent text. Turn it off and on again '
                   'to include pictures and video, or approve this post yourself.')
CHANGED = ('The pictures or video on this post changed after Autopilot was switched on. '
           'Check the post and approve it yourself.')
CHANGED_AFTER_RELEASE = ('The pictures or video on this post changed while it was being sent. '
                         'Check the post and approve it again.')
UNAPPROVED_CODE = 'media_unapproved'


def _refuse(message: str, code: str):
    from mc.desk_autopilot import Refusal      # lazy: desk_autopilot imports this module
    return Refusal(message, code)


def file_list(piece: dict, *, fresh: bool = True) -> list[list]:
    """[[asset id, SHA-256]] in order: what a per-post approval records."""
    return [[a.get('id'), _stamp._file_sha(a.get('path'), fresh)] for a in piece.get('assets') or []]


def _name(asset: dict) -> str:
    return str(asset.get('title') or Path(str(asset.get('path') or 'file')).name)


def _kind(asset: dict) -> str:
    from mc import desk_pieces as pieces
    return str(pieces.asset_kind_for(asset.get('path') or '') or asset.get('kind'))


def _unapproved(piece: dict, asset_ids: list) -> str:
    kinds = {_kind(a) for a in piece.get('assets') or [] if a.get('id') in asset_ids}
    what = 'a video' if kinds == {'video'} else 'a picture' if kinds == {'image'} else 'a file'
    return f'This post has {what} nobody has approved yet. Check it and approve this post.'


def _not_saved(label: str, platform: str | None) -> str:
    from mc import desk_media_consent as consent
    if not consent.can_save(platform):
        return (f'Clayrune cannot save the Pictures and video permission for {label} yet, so Autopilot will '
                f'not send files from it. Approve this post yourself.')
    return (f'{label} has no saved Permissions, so Autopilot will not send pictures or video from it. Open '
            f"{label}'s Permissions, turn on Post and Pictures and video, and save. {_APPROVE}")


def describe(piece: dict) -> list[dict]:
    """Name and kind of each attached file, for the screens that say what goes out.
    The name is the real file name: a title can be set to anything."""
    return [{'name': Path(str(a.get('path') or 'file')).name, 'kind': _kind(a)}
            for a in piece.get('assets') or []]


def agreed_to(store: dict, files: dict) -> list[dict]:
    """Every file a new grant agrees to (its `files` map), each once, for the
    Confirm sheet: what the person is shown is exactly what is recorded."""
    from mc import desk_pieces as pieces
    out: dict = {}
    for piece_id, listed in files.items():
        piece = (store.get('pieces') or {}).get(piece_id) or {}
        assets = {a.get('id'): a for a in piece.get('assets') or []}
        for asset_id, sha in listed:
            asset = assets.get(asset_id) or {}
            path = str(asset.get('path') or '')
            name, kind = Path(path or 'file').name, _kind(asset)
            out.setdefault((sha, name), {
                'name': name, 'kind': kind, 'readable': sha != _stamp.UNREADABLE,
                'src': pieces._src_for(path, kind) if path else None,
                'play': pieces._play_for(path, kind) if path else None})
    return list(out.values())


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
    if assets and not consent.saved_allow(acc.get('id'), platform, store=store):
        return _refuse(_not_saved(label, platform), 'media_permission')
    if problems := approval.refusals(piece, acc, store=store):
        text = problems[0].rstrip('.')
        return _refuse(f'{text[:1].upper()}{text[1:]}. {_APPROVE}', 'media_refused')
    # Last: every reason above needs a fix that approving the post would not give.
    if new := _agreed.unagreed(store, str(piece.get('campaign_id') or ''), approved, current):
        return _refuse(_unapproved(piece, new), UNAPPROVED_CODE)
    return None


def release_binding(piece: dict, approved: dict) -> dict:
    """What `version.autopilot_files` records when the tick releases a version."""
    return {'activation': approved['at'], 'media': file_list(piece)}


def release_source(store: dict, piece: dict, version: dict, approved: dict, acc: dict) -> dict:
    """The version as `desk_publish_media.plan` reads it for an Autopilot send:
    the released files stand where a per-post stamp's files would. Raises
    `MediaUploadError` unless the attached files are exactly the released ones,
    each is content a person agreed to, and the account's saved Permissions allow
    them. The publisher reads the result and never stores it."""
    from mc import desk_media_consent as consent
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
    refused = None
    if current and not consent.saved_allow(acc.get('id'), acc.get('platform'), store=store):
        label = str(acc.get('label') or acc.get('identity') or acc.get('id'))
        refused = (_not_saved(label, acc.get('platform')), 'media_permission')
    elif new := _agreed.unagreed(store, str(piece.get('campaign_id') or ''), approved, current):
        refused = (_unapproved(piece, new), UNAPPROVED_CODE)
    if refused:
        error = MediaUploadError(refused[0])
        error.code = refused[1]
        raise error
    return {**version, 'approved': {'shown': {'media': current}}}
