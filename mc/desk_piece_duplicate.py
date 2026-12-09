"""C4: atomically copy saved post content into an unapproved draft.

Media remain library references. New attachment/version identities keep later
edits independent; no schedule, approval, outcome or claim verdict is inherited.

`version_id` is the calendar's resubmit (a published post dragged to another
day): that one version's text and account, its own copies of the media files, and
the new day. It records `copied_from`, which is what lets Undo (`discard_copy`)
remove it while nothing on it is approved.
"""
from copy import deepcopy

from mc import desk, desk_pieces as pieces
from mc.core import _log, now_iso

_DISCARDABLE = ('drafting', 'needs_review', 'planned', 'blocked')


def _own_file(real, kind, written: list):
    """A second copy of `real` in the library, through the upload writer."""
    with open(real, 'rb') as stream:
        dest, _ = pieces._write_library_file(real.name, stream, pieces.UPLOAD_FOLDER, media_kind=kind)
    written.append(dest)
    return dest.resolve()


def _unwrite(written: list) -> None:
    for path in written:
        try:
            path.unlink()
        except OSError as e:
            _log(f'[desk] removing a half-made media copy failed: {e}', flush=True)


def duplicate_post(piece_id: str, campaign_id=None, *, new_id=None, without_campaign=False,
                   version_id=None, scheduled_at=None, planned_at=None) -> dict:
    if new_id is not None and not (isinstance(new_id, str) and pieces._CLIENT_ID.fullmatch(new_id)):
        raise pieces.PieceError('piece id must be 1-80 letters, digits, - or _')
    if version_id is None and (scheduled_at or planned_at):
        raise pieces.PieceError('a time can only be given with version_id')
    scheduled_at, planned_at = pieces._clean_when(scheduled_at), pieces._clean_when(planned_at)
    with desk._store_lock:
        store = desk._read_store()
        source = pieces._find(store, piece_id)
        only = pieces._find_version(source, version_id) if version_id is not None else None
        if source.get('kind') != 'post':
            raise pieces.PieceError('only posts can be duplicated in the composer')
        target_id = campaign_id
        if campaign_id is None and not without_campaign:
            target_id = source.get('campaign_id')
        target = pieces._campaign_of(store, target_id) if target_id is not None else {}
        if target.get('state') == 'dropped':
            raise pieces.PieceError('restore this campaign before adding a post', 409)
        project_id = target.get('project_id') if target_id is not None else source.get('project_id')
        if target_id is None and project_id is None:
            source_campaign = (store.get('campaigns') or {}).get(source.get('campaign_id')) or {}
            project_id = source_campaign.get('project_id')
        all_pieces = pieces._pieces(store)
        if new_id is not None and new_id in all_pieces:
            raise pieces.PieceError('a piece with that id already exists', 409)
        now = now_iso()
        assets, found = [], []
        for asset in source.get('assets') or []:
            # Refuse the whole operation if a saved attachment is unavailable.
            real = pieces._resolve_under_uploads(asset.get('path'))
            kind = pieces.asset_kind_for(real.name)
            if kind is None:
                raise pieces.PieceError(pieces.MEDIA_FORMAT_ERROR)
            found.append((asset, real, kind))
        written: list = []
        try:
            for asset, real, kind in found:
                if only is not None:
                    real = _own_file(real, kind, written)
                assets.append({
                    'id': desk._new_id('asset'), 'kind': kind,
                    'title': asset.get('title') or real.name,
                    'path': pieces._rel_of(real), 'added_at': now,
                    **({'provenance': deepcopy(asset['provenance'])} if asset.get('provenance') else {}),
                })
        except BaseException:
            _unwrite(written)
            raise
        bound = (target.get('plan') or {}).get('accounts') or []
        known = store.get('accounts') or {}
        versions, seen = [], set()
        from mc.desk_autopilot import require_review
        for version in ([only] if only is not None else source.get('versions') or []):
            account = version.get('account_id') or ''
            if ((target_id is not None and account not in bound) or account not in known or account in seen
                    or version.get('state') in ('archived', 'skipped')):
                continue
            seen.add(account)
            # One version: its text becomes the post's own text.
            body = '' if only is not None else version.get('body') or ''
            copy = pieces._new_version(account, body=body, fmt=version.get('format'))
            require_review(copy)
            versions.append(copy)
        post = {
            'id': new_id or desk._new_id('piece'), 'campaign_id': target_id,
            'project_id': project_id,
            'kind': 'post',
            'title': (source.get('title') or 'New post')[:pieces.MAX_TITLE - 7] + ' (copy)',
            'body': pieces._effective_body(source, only) if only is not None else source.get('body') or '',
            'word_count': source.get('word_count'),
            'source': deepcopy(source.get('source')), 'claims': deepcopy(source.get('claims') or []),
            'assets': assets, 'versions': versions, 'draft_status': 'drafting',
            'autopilot_review_required': True,
            'created_at': now, 'updated_at': now,
        }
        if only is not None:
            post['copied_from'] = {'piece_id': piece_id, 'version_id': version_id}
            if versions:
                versions[0]['scheduled_at'] = scheduled_at
            if planned_at:
                post['planned_at'] = planned_at
        all_pieces[post['id']] = post
        try:
            desk._write_store(store)
        except BaseException:
            _unwrite(written)
            raise
        return pieces.v1_piece(post)


def discard_copy(piece_id: str) -> None:
    """Undo of a resubmit copy. Refused once anything on it is approved or sent.
    The copied media stay in the library, as for any removed attachment."""
    with desk._store_lock:
        store = desk._read_store()
        piece = pieces._find(store, piece_id)
        if not piece.get('copied_from'):
            raise pieces.PieceError('this post is not a calendar copy', 409)
        if any(v.get('state') not in _DISCARDABLE for v in piece.get('versions') or []):
            raise pieces.PieceError('this copy has moved on since it was made: delete it from the post', 409)
        pieces._delete_piece_locked(store, piece_id)
        desk._write_store(store)
