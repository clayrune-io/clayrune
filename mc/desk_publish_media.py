"""Pictures and video on an automatic post: which files go out, and proof they
are the files a person approved.

`desk_publish.publish()` asks this module for the media of the version it is
about to send, hands the platform modules (`desk_publish_media_x`,
`desk_publish_media_linkedin`) the plan, and posts only if every upload
succeeded. Nothing here posts.

## The approval binds the exact bytes

Approving a version stamps each attached file's id and SHA-256
(`desk_release_stamp.shown_parts`, key `media`); the publisher refuses a send
whose stamp no longer matches (`MEDIA_CHANGED`). This module closes the gap
that check leaves: a file replaced AFTER the stamp was compared and BEFORE its
bytes left. Every `MediaFile` carries the hash the person approved, and every
byte stream sent is hashed on the way out and compared with it. A mismatch
raises `MediaUploadError`, so the platform call that would publish never runs.
A file already uploaded by then is an unattached upload, not a post.

## All or nothing

Any failed upload raises `MediaUploadError`; `desk_publish` turns it into a
`PublishError` that is NOT `maybe_posted` (nothing was posted), so the version
lands in `failed`, which a human can approve again. There is no text-only
fallback: a post that was approved with a picture is never sent without it.

Nothing retries. A retry is a new, human-approved attempt that uploads again.
"""
from __future__ import annotations

import hashlib
import http.client
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from mc import desk_media_probe as _probe
from mc import desk_pieces as _pieces

HTTP_TIMEOUT_S = 60


class MediaUploadError(Exception):
    """A picture or video could not be sent, so the post is not sent. `str(e)`
    is a plain sentence for the person who approved it."""

    code = 'media'
    refused_file = False    # the platform would not take the file itself (MC-1254: re-encode once)


@dataclass(frozen=True)
class MediaFile:
    asset_id: str
    path: Path
    name: str
    approved_sha: str
    facts: dict

    @property
    def kind(self) -> str:
        return self.facts['kind']

    @property
    def size(self) -> int:
        return self.facts['size']


def plan(piece: dict, version: dict) -> list[MediaFile]:
    """The media of this version, in the order approved, each with the hash the
    approval recorded. Empty for a text-only post. Raises `MediaUploadError`
    when an attached file is not in the stamp or cannot be read."""
    assets = piece.get('assets') or []
    if not assets:
        return []
    stamp: dict = version.get('approved') if isinstance(version.get('approved'), dict) else {}  # type: ignore[assignment]
    approved = {m[0]: m[1] for m in ((stamp.get('shown') or {}).get('media') or []) if len(m) == 2}
    files = []
    for asset in assets:
        sha = approved.get(asset.get('id'))
        if not sha:
            raise MediaUploadError(f'{_label(asset)} was not part of what was approved: approve the post again')
        try:
            real = _pieces._resolve_under_uploads(asset.get('path'))
        except _pieces.PieceError as e:
            raise MediaUploadError(f'{_label(asset)} cannot be read ({e})') from e
        facts = _probe.probe(real)
        if facts.get('format') is None or facts.get('kind') is None:
            raise MediaUploadError(f'{_label(asset)} is not a picture or video the platform takes')
        files.append(MediaFile(asset['id'], real, _label(asset), sha, facts))
    return files


def _label(asset: dict) -> str:
    return f'"{asset.get("title") or Path(str(asset.get("path") or "file")).name}"'


def _digest_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_unchanged(mf: MediaFile) -> None:
    """Before any byte of it is sent: the file on disk is still the approved one."""
    try:
        now = _digest_file(mf.path)
    except OSError as e:
        raise MediaUploadError(f'{mf.name} cannot be read ({e})') from e
    if now != mf.approved_sha:
        raise MediaUploadError(f'{mf.name} was changed after it was approved: approve the post again')


class Sent:
    """Hash of the bytes actually sent for one file; `finish()` compares it with
    what was approved."""

    def __init__(self, mf: MediaFile):
        self.mf = mf
        self._h = hashlib.sha256()
        self._n = 0

    def add(self, data: bytes) -> bytes:
        self._h.update(data)
        self._n += len(data)
        return data

    def finish(self) -> None:
        if self._n != self.mf.size or self._h.hexdigest() != self.mf.approved_sha:
            raise MediaUploadError(f'{self.mf.name} was changed while it was being sent: approve the post again')


def segments(mf: MediaFile, size: int, sent: Sent) -> Iterator[tuple[int, bytes]]:
    """(index, bytes) pieces of `size`, hashed into `sent` as they are produced."""
    try:
        with open(mf.path, 'rb') as f:
            index = 0
            while True:
                data = f.read(size)
                if not data:
                    return
                yield index, sent.add(data)
                index += 1
    except OSError as e:
        raise MediaUploadError(f'{mf.name} cannot be read ({e})') from e


def whole(mf: MediaFile) -> bytes:
    """The whole file, only after its hash matched what was approved."""
    try:
        data = mf.path.read_bytes()
    except OSError as e:
        raise MediaUploadError(f'{mf.name} cannot be read ({e})') from e
    sent = Sent(mf)
    sent.add(data)
    sent.finish()
    return data


def http_failure(platform: str, step: str, e: Exception) -> MediaUploadError:
    """One plain error for a failed call: what step, what the platform said."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            detail = e.read(2048).decode('utf-8', errors='replace')
        except (OSError, ValueError, http.client.HTTPException):
            detail = ''
        if platform == 'X' and 400 <= e.code < 500:
            from mc.desk_x_refusal import describe
            reason, code = describe(e.code, detail, step=step)
            error = MediaUploadError(reason)
            error.code = code
            error.refused_file = code == 'edit_media'
            return error
        error = MediaUploadError(f'{platform} refused the {step} (HTTP {e.code}): {detail}')
        if e.code in (401, 403):
            error.code = 'reconnect'
        elif e.code == 429 or e.code >= 500:
            error.code = 'retry'
        else:
            error.refused_file = True
        return error
    if isinstance(e, (urllib.error.URLError, TimeoutError, OSError)):
        error = MediaUploadError(f'{platform} did not answer the {step} ({e}). Nothing was posted.')
        error.code = 'retry'
        return error
    return MediaUploadError(f'{platform} {step} failed unexpectedly: {e}')
