"""Upload an approved post's pictures and video to X, then hand back the media
ids `POST /2/tweets` attaches. Every call is one `urllib` request; nothing else
in the Desk may reach `api.x.com` (see `mc/desk_publish.py`).

## Contract, read from the official docs on 2026-12-11 (docs.x.com, OpenAPI 2.175)

  * `POST /2/media/upload` (simple upload): JSON `{media: <base64>,
    media_category}`; "for images and small files only". Answers
    `{data: {id, media_key, size, expires_after_secs, processing_info?}}`.
    https://docs.x.com/x-api/media/upload-media.md , .../media/introduction.md
  * Chunked upload, for video and animated GIF ("Use chunked upload for all
    videos"):
      INIT      `POST /2/media/upload/initialize`  JSON `{media_type,
                total_bytes, media_category}` -> `{data: {id, media_key,
                expires_after_secs}}`
      APPEND    `POST /2/media/upload/{id}/append`  JSON `{media: <base64>,
                segment_index}` (0..9999) -> `{data: {expires_at}}`; a segment
                is up to 8 MB, "in a JSON body keep it to 4 MB or less"
      FINALIZE  `POST /2/media/upload/{id}/finalize` -> `{data: {id, size,
                processing_info: {state, check_after_secs}}}`
      STATUS    `GET /2/media/upload?command=STATUS&media_id={id}` ->
                `processing_info.state` pending | in_progress | succeeded |
                failed, waiting `check_after_secs` between calls
    https://docs.x.com/x-api/media/quickstart/media-upload-chunked.md ,
    .../initialize-media-upload.md , .../append-media-upload.md ,
    .../finalize-media-upload.md , .../get-media-upload-status.md
  * `POST /2/tweets` takes `media: {media_ids: [..]}` (1 to 20 ids, each
    `^[0-9]{1,19}$`, "in the order given"); "A Post may include up to 20
    photos, 1 animated GIF, or 1 video." https://docs.x.com/x-api/posts/create-post.md
  * Scope: every upload endpoint lists `OAuth2UserToken` with scope `media`
    ("Upload and access media, such as photos and videos, on your behalf") in
    the spec. The brief for this build said `media.write`; the current spec has
    no such scope, so `REQUIRED_SCOPES` accepts either name.
  * Limits (media introduction + best-practices pages): image 5 MB (JPG, PNG,
    GIF, WEBP), animated GIF 15 MB chunked, video 512 MB and 20 minutes without
    X Premium (0.5 s minimum), MP4/MOV/WebM/MPEG-TS accepted by `media_type`.
  * PRICE: none of those pages states a price for media upload or for a post
    with media, so no media charge is added to `desk_spend_guard`. The post
    itself is reserved exactly as a text post is (`desk_spend_guard.post_cost`).
    If X later prices uploads, the charge belongs in `desk_spend_guard`, not here.

Not in the docs, so not assumed: a `processing_info` error text (a `failed`
state is reported without a reason), and whether an app-only token may upload
(only user tokens are documented; this module uses the account's sign-in).
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.parse
import urllib.request

from mc import desk_oauth as _oauth
from mc.desk_publish_media import (HTTP_TIMEOUT_S, MediaFile, MediaUploadError, Sent, check_unchanged,
                                   http_failure, segments, whole)

X_API_BASE = 'https://api.x.com/2'
# Either spelling satisfies the check: the spec says `media`, the brief said `media.write`.
REQUIRED_SCOPES = ('media', 'media.write')
SEGMENT_BYTES = 3 * 1024 * 1024      # 4 MiB once base64'd: inside the documented JSON limit
STATUS_DEADLINE_S = 600              # give up on processing after ten minutes
DEFAULT_CHECK_AFTER_S = 2
_MEDIA_ID = re.compile(r'^[0-9]{1,19}$')
_MEDIA_TYPES = {'png': 'image/png', 'jpeg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp',
                'mp4': 'video/mp4', 'mov': 'video/quicktime', 'webm': 'video/webm'}

# Injection points for time only, so a test does not wait on `check_after_secs`.
_sleep = time.sleep
_monotonic = time.monotonic


def media_category(mf: MediaFile) -> str:
    if mf.kind == 'video':
        return 'tweet_video'
    return 'tweet_gif' if (mf.facts.get('frames') or 0) > 1 else 'tweet_image'


# -- scope -------------------------------------------------------------------------

def scope_problem(account_arg: str | None, label: str, *, allow_unknown: bool = False) -> str | None:
    """A plain sentence when this X sign-in is not KNOWN to carry the media
    scope, else None. `account_arg` is `desk_account_refs.oauth_arg` (None = the
    legacy sign-in). The answer comes from the grant the sign-in recorded in its
    non-secret vault metadata (`desk_oauth.granted_scopes`): no access or refresh
    token is opened. For an explicit immediate release an unknown grant can be
    checked by X on upload. Scheduling still needs recorded media permission."""
    granted = _oauth.granted_scopes('x', account_arg)
    # Older sign-ins omitted scopes from metadata. For one attended release
    # the upload itself can answer whether the token is allowed.
    if allow_unknown and granted is None:
        return None
    if granted is not None and any(s in granted for s in REQUIRED_SCOPES):
        return None
    return (f'{label} was connected without permission to upload pictures and video: '
            f'reconnect {label} to allow media')


# -- HTTP --------------------------------------------------------------------------

def _call(token: str, method: str, path: str, payload: dict | None, step: str) -> dict:
    data = json.dumps(payload).encode('utf-8') if payload is not None else (b'' if method == 'POST' else None)
    headers = {'Authorization': f'Bearer {token}'}
    if method == 'POST':
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(f'{X_API_BASE}{path}', data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
            raw = r.read().decode('utf-8')
    except Exception as e:
        raise http_failure('X', step, e) from e
    try:
        body = json.loads(raw) if raw.strip() else {}
    except ValueError as e:
        raise MediaUploadError(f'X answered the {step} with something that is not JSON') from e
    if not isinstance(body, dict):
        raise MediaUploadError(f'X answered the {step} with an unexpected shape')
    return body


def _media_id(body: dict, step: str) -> str:
    media_id = str(((body.get('data') or {}).get('id')) or '')
    if not _MEDIA_ID.match(media_id):
        raise MediaUploadError(f'X answered the {step} without a usable media id')
    return media_id


# -- one file ------------------------------------------------------------------------

def _upload_image(token: str, mf: MediaFile) -> str:
    check_unchanged(mf)
    body = _call(token, 'POST', '/media/upload',
                 {'media': base64.b64encode(whole(mf)).decode('ascii'), 'media_category': media_category(mf)},
                 f'upload of {mf.name}')
    media_id = _media_id(body, f'upload of {mf.name}')
    _await_processing(token, media_id, (body.get('data') or {}).get('processing_info'), mf, require_state=False)
    return media_id


def _upload_chunked(token: str, mf: MediaFile) -> str:
    check_unchanged(mf)
    media_type = _MEDIA_TYPES.get(mf.facts['format'])
    if media_type is None:
        raise MediaUploadError(f'X does not take {mf.name} ({mf.facts["format"]})')
    init = _call(token, 'POST', '/media/upload/initialize',
                 {'media_type': media_type, 'total_bytes': mf.size, 'media_category': media_category(mf)},
                 f'start of the upload of {mf.name}')
    media_id = _media_id(init, f'start of the upload of {mf.name}')
    sent = Sent(mf)
    for index, chunk in segments(mf, SEGMENT_BYTES, sent):
        _call(token, 'POST', f'/media/upload/{media_id}/append',
              {'media': base64.b64encode(chunk).decode('ascii'), 'segment_index': index},
              f'upload of part {index + 1} of {mf.name}')
    sent.finish()
    fin = _call(token, 'POST', f'/media/upload/{media_id}/finalize', None, f'finish of the upload of {mf.name}')
    _await_processing(token, media_id, (fin.get('data') or {}).get('processing_info'), mf, require_state=True)
    return media_id


def _processing_state(info: object, mf: MediaFile) -> tuple[str, int]:
    """(state, seconds to wait before asking again) from one `processing_info`.
    Only X's four documented states are understood; any other answer is a failed
    upload, never a reason to go on to the post."""
    fields: dict = info if isinstance(info, dict) else {}
    state = fields.get('state')
    if state not in ('pending', 'in_progress', 'succeeded', 'failed'):
        raise MediaUploadError(f'X did not say whether {mf.name} was ready (its answer: {state!r}), '
                               'so nothing was posted')
    after = fields.get('check_after_secs')
    if isinstance(after, (int, float)) and not isinstance(after, bool):
        return state, max(1, int(after))
    return state, DEFAULT_CHECK_AFTER_S


def _await_processing(token: str, media_id: str, info: dict | None, mf: MediaFile, *, require_state: bool) -> None:
    """Return only when X has said, in so many words, that the media `succeeded`:
    the post is made after this and not otherwise. `info` is the `processing_info`
    the upload or finalize answered with. Its absence means "ready at once" for a
    picture (`require_state=False`); a video or GIF (`require_state=True`) is
    always confirmed by a STATUS answer. A STATUS answer that carries errors
    only, no `processing_info`, or an unknown state fails the upload."""
    deadline = _monotonic() + STATUS_DEADLINE_S
    if info is None and not require_state:
        return
    wait = DEFAULT_CHECK_AFTER_S
    while True:
        if info is not None:
            state, wait = _processing_state(info, mf)
            if state == 'succeeded':
                return
            if state == 'failed':
                error = MediaUploadError(f'X could not process {mf.name}: it failed on their side')
                error.refused_file = True
                raise error
        if _monotonic() >= deadline:
            error = MediaUploadError(f'X was still processing {mf.name} after {STATUS_DEADLINE_S // 60} minutes, '
                                     'so nothing was posted')
            error.code = 'retry'
            raise error
        _sleep(wait)
        query = urllib.parse.urlencode({'command': 'STATUS', 'media_id': media_id})
        answer = _call(token, 'GET', f'/media/upload?{query}', None, f'status check of {mf.name}')
        data = answer.get('data')
        info = data.get('processing_info') if isinstance(data, dict) else None
        if info is None:
            raise MediaUploadError(f'X answered the status check of {mf.name} without its processing state '
                                   f'({json.dumps(answer)[:200]}), so nothing was posted')


def upload_all(token: str, files: list[MediaFile]) -> list[str]:
    """Media ids in the order of `files`. Raises `MediaUploadError` on the first
    failure; whatever was already uploaded stays unattached on X's side and is
    never posted."""
    ids = []
    for mf in files:
        gif_or_video = mf.kind == 'video' or media_category(mf) == 'tweet_gif'
        ids.append(_upload_chunked(token, mf) if gif_or_video else _upload_image(token, mf))
    return ids
