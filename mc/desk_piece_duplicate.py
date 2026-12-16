"""C4: atomically copy saved post content into an unapproved draft.

Media remain library references. New attachment/version identities keep later
edits independent; no schedule, approval, outcome or claim verdict is inherited.

`version_id` is the calendar's resubmit (a published post dragged to another
day): that one version's text and account, its own copies of the media files, and
the new day. It records `copied_from`, which is what lets Undo (`discard_copy`)
remove it while nothing on it is approved.
"""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from mc import desk, desk_pieces as pieces
from mc.core import _log, now_iso

_DISCARDABLE = ('drafting', 'needs_review', 'planned', 'blocked')


def _unwrite(written: list[Path]) -> None:
    for path in written:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            _log(f'[desk] removing copied media {path.name} failed: {e}', flush=True)


def _copy_context(store, piece_id, version_id, campaign_id, without_campaign, new_id):
    source = pieces._find(store, piece_id)
    only = pieces._find_version(source, version_id) if version_id is not None else None
    if source.get('kind') != 'post':
        raise pieces.PieceError('only posts can be duplicated in the composer')
    target_id = source.get('campaign_id') if campaign_id is None and not without_campaign else campaign_id
    target = pieces._campaign_of(store, target_id) if target_id is not None else {}
    if target.get('state') == 'dropped':
        raise pieces.PieceError('restore this campaign before adding a post', 409)
    if new_id is not None and new_id in pieces._pieces(store):
        raise pieces.PieceError('a piece with that id already exists', 409)
    return source, only, target_id, target


def _media(assets):
    for asset in assets:
        real = pieces._resolve_under_uploads(asset.get('path'))
        kind = pieces.asset_kind_for(real.name)
        if kind is None:
            raise pieces.PieceError(pieces.MEDIA_FORMAT_ERROR)
        yield asset, real, kind


def duplicate_post(piece_id: str, campaign_id=None, *, new_id=None, without_campaign=False,
                   version_id=None, scheduled_at=None, planned_at=None) -> dict:
    if new_id is not None and not (isinstance(new_id, str) and pieces._CLIENT_ID.fullmatch(new_id)):
        raise pieces.PieceError('piece id must be 1-80 letters, digits, - or _')
    if version_id is None and (scheduled_at or planned_at):
        raise pieces.PieceError('a time can only be given with version_id')
    scheduled_at, planned_at = pieces._clean_when(scheduled_at), pieces._clean_when(planned_at)
    context = (piece_id, version_id, campaign_id, without_campaign, new_id)
    source_assets = []
    staged_media: list[tuple[dict, Path, str]] = []
    written: list[Path] = []
    staging_dirs: set[Path] = set()
    try:
        if version_id is not None:
            with desk._store_lock:
                source, _, _, _ = _copy_context(desk._read_store(), *context)
                source_assets = source.get('assets') or []
            # The picker lists files in Uploads itself. Keep unfinished files in a
            # private subdirectory on the same filesystem until the store can attach them.
            staging = f'{pieces.UPLOAD_FOLDER}/.resubmit-{uuid4().hex}'
            for asset, real, kind in _media(source_assets):
                staging_dirs.add(pieces._uploads_root().joinpath(*pieces.LIBRARY_ROOT, kind, staging))
                with real.open('rb') as stream:
                    dest, _ = pieces._write_library_file(real.name, stream, staging, media_kind=kind)
                written.append(dest)
                staged_media.append((asset, dest, kind))

        with desk._store_lock:
            try:
                store = desk._read_store()
                source, only, target_id, target = _copy_context(store, *context)
                current_assets = source.get('assets') or []
                if version_id is None:
                    media = list(_media(current_assets))
                else:
                    if current_assets != source_assets:
                        raise pieces.PieceError('the original media changed while copying; try again', 409)
                    media = []
                    for index, (asset, staged, kind) in enumerate(staged_media):
                        dest = staged.parent.parent / staged.name
                        if dest.exists():
                            raise pieces.PieceError('the copied media filename already exists; try again', 409)
                        staged.rename(dest)
                        written[index] = dest
                        media.append((asset, dest.resolve(), kind))
                post = _build_copy(store, source, only, target_id, target, media, new_id,
                                   scheduled_at, planned_at)
                pieces._pieces(store)[post['id']] = post
                desk._write_store(store)
            except BaseException:
                # Roll back before another Desk writer can reference the moved files.
                _unwrite(written)
                written.clear()
                raise
    except BaseException:
        _unwrite(written)
        raise
    finally:
        for folder in staging_dirs:
            try:
                folder.rmdir()
            except FileNotFoundError:
                continue
            except OSError as e:
                _log(f'[desk] removing resubmit staging folder failed: {e}', flush=True)

    # The response hashes media for the approval digest. Keep that I/O outside
    # the lock as well, using the accounts from the transaction that made the copy.
    return pieces.v1_piece(post, store.get('accounts') or {})


def _build_copy(store, source, only, target_id, target, media, new_id, scheduled_at, planned_at):
    from mc.desk_autopilot import require_review

    project_id = target.get('project_id') if target_id is not None else source.get('project_id')
    if target_id is None and project_id is None:
        source_campaign = (store.get('campaigns') or {}).get(source.get('campaign_id')) or {}
        project_id = source_campaign.get('project_id')
    now = now_iso()
    assets = [{
        'id': desk._new_id('asset'), 'kind': kind,
        'title': asset.get('title') or real.name,
        'path': pieces._rel_of(real), 'added_at': now,
        **({'provenance': deepcopy(asset['provenance'])} if asset.get('provenance') else {}),
    } for asset, real, kind in media]
    bound = (target.get('plan') or {}).get('accounts') or []
    known = store.get('accounts') or {}
    versions, seen = [], set()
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
        post['copied_from'] = {'piece_id': source['id'], 'version_id': only['id']}
        post['resubmit_media_paths'] = [asset['path'] for asset in assets]
        if versions:
            versions[0]['scheduled_at'] = scheduled_at
        if planned_at:
            post['planned_at'] = planned_at
    return post


def discard_copy(piece_id: str) -> None:
    """Undo an unapproved resubmit and remove its unshared, owned files."""
    from mc import desk_studio_items

    with desk._store_lock:
        store = desk._read_store()
        piece = pieces._find(store, piece_id)
        if not piece.get('copied_from'):
            raise pieces.PieceError('this post is not a calendar copy', 409)
        if any(v.get('state') not in _DISCARDABLE for v in piece.get('versions') or []):
            raise pieces.PieceError('this copy has moved on since it was made: delete it from the post', 409)
        pieces._delete_piece_locked(store, piece_id)
        owned = piece.get('resubmit_media_paths') or []
        removable: list[Path] = []
        if owned:
            attached, in_boards = desk_studio_items._references(store)
            shared = {Path(path) for path in attached.keys() | in_boards.keys()}
            for rel in owned:
                if Path(rel) in shared:
                    continue
                try:
                    real = pieces._resolve_under_uploads(rel)
                except pieces.PieceError as e:
                    if e.status != 404:
                        _log(f'[desk] could not resolve copied media for Undo: {e}', flush=True)
                    continue
                if pieces._rel_of(real) == rel:
                    removable.append(real)
        # If saving the deletion fails, the existing post still needs its files.
        desk._write_store(store)
        _unwrite(removable)
