"""Upload an approved post's pictures and video to LinkedIn and return the
`content` block `POST /rest/posts` takes. Every call is one `urllib` request;
nothing else in the Desk may reach `api.linkedin.com` (see `mc/desk_publish.py`).

## Contract, read from learn.microsoft.com on 2026-12-11

Page dates are each page's own `updated_at`. Base:
https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/

  * Images API (images-api, updated 2026-06-24). `POST /rest/images?action=
    initializeUpload` with `{initializeUploadRequest: {owner: "urn:li:
    organization:<id>"}}` answers `{value: {uploadUrl, uploadUrlExpiresAt,
    image: "urn:li:image:..."}}`. The bytes go to `uploadUrl` with a PUT and the
    bearer token (vector-asset-api, updated 2026-01-28: "Use a PUT method to
    upload the image"). `GET /rest/images/{urn}` answers `status`: PROCESSING |
    PROCESSING_FAILED | AVAILABLE | WAITING_UPLOAD. JPG, GIF (up to 250 frames)
    and PNG, fewer than 36,152,320 pixels; no byte limit is stated.
  * Videos API (videos-api, updated 2026-03-02). `POST /rest/videos?action=
    initializeUpload` with `{initializeUploadRequest: {owner, fileSizeBytes,
    uploadCaptions: false, uploadThumbnail: false}}` answers `{value: {video:
    "urn:li:video:...", uploadInstructions: [{firstByte, lastByte, uploadUrl}],
    uploadToken, uploadUrlsExpireAt}}`. Each 4 MiB part (byte ranges are
    inclusive: 0-4194303, 4194304-8388607, ...) is PUT to its `uploadUrl` with
    `Content-Type: application/octet-stream` and NO Authorization header
    (vector-asset-api: "shouldn't include an OAuth token"); the response's
    `ETag` header is kept. `POST /rest/videos?action=finalizeUpload` with
    `{finalizeUploadRequest: {video, uploadToken, uploadedPartIds: [etags in
    part order]}}` answers 200. `GET /rest/videos/{urn}` polls `status`
    (same four values). MP4 only, 75 KB to 500 MB, 3 seconds to 30 minutes. The
    page also says "Maximum allowed Videos size is 5GB" in the `fileSizeBytes`
    row; the 500 MB specification line is the stricter and is used.
  * Posts API (posts-api, updated 2026-05-13; multiimage-post-api, updated
    2026-04-30). One image or one video: `content: {media: {id: <urn>}}`. Two
    to twenty images: `content: {multiImage: {images: [{id: <urn>}, ..]}}`
    ("Minimum of 2 images and maximum of 20 images"). 201 with the post URN in
    the `x-restli-id` header.
  * Scope: uploads accept `w_organization_social` (the scope the text post
    already needs) among others, so media adds no scope. The token is a
    pasted vault secret with no scope record, so there is nothing to check and
    nothing is checked: LinkedIn refuses the upload, and nothing posts, if
    the token cannot.
  * Headers on every `api.linkedin.com` call: `Linkedin-Version: YYYYMM` and
    `X-Restli-Protocol-Version: 2.0.0` (versioning page, updated 2026-11-16:
    latest 202611; 202601 sunsets 2027-01-15). The version is
    `desk_publish.LINKEDIN_API_VERSION`.
  * PRICE: the pages state none. LinkedIn posting is free in `desk_spend_guard`
    and stays so.

Not in the docs, so not assumed: the success status of the image PUT (the
legacy Assets page shows 201; any 2xx is accepted), and whether `altText`
applies to video (none is sent).
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from mc.desk_publish_media import (HTTP_TIMEOUT_S, MediaFile, MediaUploadError, Sent, check_unchanged,
                                   http_failure, whole)

API_BASE = 'https://api.linkedin.com/rest'
PART_BYTES = 4 * 1024 * 1024
STATUS_DEADLINE_S = 600
POLL_EVERY_S = 3

_sleep = time.sleep
_monotonic = time.monotonic


def _headers(version: str, token: str | None, *, json_body: bool) -> dict[str, str]:
    h = {'Linkedin-Version': version, 'X-Restli-Protocol-Version': '2.0.0'}
    if token:
        h['Authorization'] = f'Bearer {token}'
    if json_body:
        h['Content-Type'] = 'application/json'
    return h


def _call(method: str, url: str, headers: dict, payload: dict | None, step: str, *,
          raw: bytes | None = None):
    data = raw if raw is not None else (json.dumps(payload).encode('utf-8') if payload is not None else None)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
            text = r.read().decode('utf-8', errors='replace')
            etag = r.headers.get('etag') or r.headers.get('ETag') or ''
    except Exception as e:
        raise http_failure('LinkedIn', step, e) from e
    try:
        body = json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise MediaUploadError(f'LinkedIn answered the {step} with something that is not JSON') from e
    if not isinstance(body, dict):
        raise MediaUploadError(f'LinkedIn answered the {step} with an unexpected shape')
    return body, etag


def _value(body: dict, step: str) -> dict:
    value = body.get('value')
    if not isinstance(value, dict):
        raise MediaUploadError(f'LinkedIn answered the {step} without the upload details')
    return value


def _await_available(version: str, token: str, urn: str, kind: str, mf: MediaFile) -> None:
    deadline = _monotonic() + STATUS_DEADLINE_S
    url = f'{API_BASE}/{kind}/{urllib.parse.quote(urn, safe="")}'
    while True:
        body, _ = _call('GET', url, _headers(version, token, json_body=False), None, f'status check of {mf.name}')
        status = body.get('status')
        if status == 'AVAILABLE':
            return
        if status == 'PROCESSING_FAILED':
            reason = body.get('processingFailureReason')
            error = MediaUploadError(f'LinkedIn could not process {mf.name}' + (f' ({reason})' if reason else ''))
            error.refused_file = True
            raise error
        if _monotonic() >= deadline:
            error = MediaUploadError(f'LinkedIn was still processing {mf.name} after {STATUS_DEADLINE_S // 60} '
                                     'minutes, so nothing was posted')
            error.code = 'retry'
            raise error
        _sleep(POLL_EVERY_S)


def _upload_image(version: str, token: str, owner: str, mf: MediaFile) -> str:
    check_unchanged(mf)
    init, _ = _call('POST', f'{API_BASE}/images?action=initializeUpload', _headers(version, token, json_body=True),
                    {'initializeUploadRequest': {'owner': owner}}, f'start of the upload of {mf.name}')
    value = _value(init, f'start of the upload of {mf.name}')
    urn, upload_url = value.get('image'), value.get('uploadUrl')
    if not urn or not upload_url:
        raise MediaUploadError(f'LinkedIn answered the start of the upload of {mf.name} without an image id')
    _call('PUT', upload_url, {'Authorization': f'Bearer {token}', 'Content-Type': 'application/octet-stream'},
          None, f'upload of {mf.name}', raw=whole(mf))
    _await_available(version, token, urn, 'images', mf)
    return urn


def _upload_video(version: str, token: str, owner: str, mf: MediaFile) -> str:
    check_unchanged(mf)
    init, _ = _call('POST', f'{API_BASE}/videos?action=initializeUpload', _headers(version, token, json_body=True),
                    {'initializeUploadRequest': {'owner': owner, 'fileSizeBytes': mf.size,
                                                 'uploadCaptions': False, 'uploadThumbnail': False}},
                    f'start of the upload of {mf.name}')
    value = _value(init, f'start of the upload of {mf.name}')
    urn, parts = value.get('video'), value.get('uploadInstructions')
    if not urn or not isinstance(parts, list) or not parts:
        raise MediaUploadError(f'LinkedIn answered the start of the upload of {mf.name} without upload instructions')
    sent = Sent(mf)
    etags = []
    try:
        f = open(mf.path, 'rb')
    except OSError as e:
        raise MediaUploadError(f'{mf.name} cannot be read ({e})') from e
    with f:
        for n, part in enumerate(parts, 1):
            first, last, url = part.get('firstByte'), part.get('lastByte'), part.get('uploadUrl')
            if not isinstance(first, int) or not isinstance(last, int) or last < first or not url:
                raise MediaUploadError(f'LinkedIn sent an unusable upload instruction for {mf.name}')
            f.seek(first)
            chunk = sent.add(f.read(last - first + 1))
            _, etag = _call('PUT', url, {'Content-Type': 'application/octet-stream'}, None,
                            f'upload of part {n} of {mf.name}', raw=chunk)
            # The ETag header is an HTTP entity tag, so it arrives wrapped in double
            # quotes (`"e438..."`); `uploadedPartIds` takes the bare id (the finalize
            # example in the Videos API page shows `["e4383924336106965d6cd2a111beaceb", ...]`).
            etag = etag.replace('"', '').strip()
            if not etag:
                raise MediaUploadError(f'LinkedIn did not return a receipt (ETag) for part {n} of {mf.name}')
            etags.append(etag)
    sent.finish()
    _call('POST', f'{API_BASE}/videos?action=finalizeUpload', _headers(version, token, json_body=True),
          {'finalizeUploadRequest': {'video': urn, 'uploadToken': value.get('uploadToken') or '',
                                     'uploadedPartIds': etags}},
          f'finish of the upload of {mf.name}')
    _await_available(version, token, urn, 'videos', mf)
    return urn


def upload_all(token: str, organization_id: str, files: list[MediaFile], *, version: str) -> dict:
    """The `content` block for `/rest/posts`. Raises `MediaUploadError` on the
    first failure, before any post exists."""
    owner = f'urn:li:organization:{organization_id}'
    if any(mf.kind == 'video' for mf in files):
        if len(files) != 1:
            raise MediaUploadError('LinkedIn takes one video, or pictures, in a post, not both')
        return {'media': {'id': _upload_video(version, token, owner, files[0])}}
    urns = [_upload_image(version, token, owner, mf) for mf in files]
    if len(urns) == 1:
        return {'media': {'id': urns[0]}}
    return {'multiImage': {'images': [{'id': u} for u in urns]}}
