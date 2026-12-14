"""Approval-time check of a post's pictures and video against what X and
LinkedIn will take, so a person learns the limit when they press Approve, not
when the post fails at send time.

`refusals(piece, acc)` returns plain sentences, empty when the media can go out
on that account. `desk_pieces._approval_refusals` is the only caller. It never
touches the network: it reads the files (`desk_media_probe`) and, for X, the
sign-in's granted scope from the vault.

Limits are the platforms' own, read on 2026-12-11; the sources are cited in
`desk_publish_media_x` and `desk_publish_media_linkedin`. A number the platform
does not publish (a LinkedIn picture's byte size) is not invented here. A
fact the file does not reveal (a WebM's length) is not checked, and the
platform's own refusal at upload time still stops the post whole.

X:        up to 20 pictures (5 MB each; JPG, PNG, WebP, GIF), or ONE animated
          GIF (15 MB, up to 350 frames and 1280x1080), or ONE video (MP4 or
          MOV, 512 MB, 0.5 s to 20 min, 60 fps or fewer, 32x32 up to 1920x1200,
          aspect ratio 1:3 to 3:1). Source: docs.x.com/x-api/media/quickstart/
          best-practices, read 2026-12-11 (the page carries no date). Its codec
          lines (H.264 High, AAC-LC, YUV 4:2:0, no open GOP) are recommendations
          or need a stream decode, so they are not checked.
LinkedIn: 1 to 20 pictures (JPG, PNG, GIF; under 36,152,320 pixels; a GIF up to
          250 frames), or ONE MP4 video (75 KB to 500 MB, 3 s to 30 min).
"""
from __future__ import annotations

from pathlib import Path

from mc import desk_media_probe as _probe
from mc import desk_pieces as _pieces

MB = 1024 * 1024
X_MAX_PICTURES = 20
X_PICTURE_BYTES = 5 * MB
X_GIF_BYTES = 15 * MB
X_VIDEO_BYTES = 512 * MB
X_VIDEO_MIN_S, X_VIDEO_MAX_S = 0.5, 20 * 60
X_VIDEO_MAX_FPS = 60
X_VIDEO_MIN_SIDE = 32                       # both sides at least 32 pixels
X_VIDEO_MAX_LONG, X_VIDEO_MAX_SHORT = 1920, 1200     # X help center; docs.x.com says 1280x1024 (Ron, via Dave, 2026-12-11: 1080p must pass)
X_VIDEO_MIN_RATIO, X_VIDEO_MAX_RATIO = 1 / 3, 3.0       # width / height, 1:3 to 3:1
X_GIF_MAX_FRAMES = 350
X_GIF_MAX_W, X_GIF_MAX_H = 1280, 1080
X_GIF_MAX_PIXELS = 300_000_000              # width * height * frames
LI_MAX_PICTURES = 20
LI_MAX_PIXELS = 36_152_320
LI_MAX_GIF_FRAMES = 250
LI_VIDEO_MIN_BYTES, LI_VIDEO_MAX_BYTES = 75 * 1024, 500 * MB
LI_VIDEO_MIN_S, LI_VIDEO_MAX_S = 3, 30 * 60

PLATFORMS = ('x', 'linkedin')


def _name(asset: dict) -> str:
    return f'"{asset.get("title") or Path(str(asset.get("path") or "file")).name}"'


def _mb(n: int) -> str:
    return f'{n / MB:.1f} MB'


def _mins(s: float) -> str:
    return f'{s / 60:.1f} minutes' if s >= 60 else f'{s:.1f} seconds'


def _facts(piece: dict) -> list[tuple[dict, dict]]:
    """(asset, probe facts) for every attachment that can be read. One that
    cannot is left out: `approve_version` already reports an unreadable file."""
    out = []
    for asset in piece.get('assets') or []:
        try:
            real = _pieces._resolve_under_uploads(asset.get('path'))
        except _pieces.PieceError:
            continue
        out.append((asset, _probe.probe(real)))
    return out


def refusals(piece: dict, acc: dict, *, store: dict | None = None, publish_now: bool = False) -> list[str]:
    """Why this piece's media cannot go out on this automatic account."""
    platform = acc.get('platform')
    label = acc.get('label') or acc.get('identity') or acc.get('id')
    assets = piece.get('assets') or []
    if platform == 'blog' and acc.get('account_kind') == 'own_website':
        kinds = [_pieces.asset_kind_for(asset.get('path') or '') for asset in assets]
        if piece.get('kind') == 'video' and 'video' not in kinds:
            return ['Attach the video before publishing this post to the website.']
        return ['Replace unsupported attachments with pictures or videos.'] if None in kinds else []
    if platform not in PLATFORMS:
        return [f'the publisher cannot send pictures or video to {platform}: '
                'put it on an account you publish by hand, or remove the media'] if assets or piece.get('kind') == 'video' else []
    facts = _facts(piece)
    problems: list[str] = []
    if piece.get('kind') == 'video' and not any(f['kind'] == 'video' for _, f in facts):
        problems.append('this is a video post but it has no video file attached')
    if not assets:
        return problems
    from mc import desk_media_consent as _consent
    if not publish_now and (denied := _consent.refusal(acc.get('id'), platform, str(label), store=store)):
        problems.append(denied)
    problems += _x_problems(facts) if platform == 'x' else _linkedin_problems(facts)
    # Immediate releases retain their human stamp. The publisher checks the
    # effective grant after token refresh, before it can upload or create.
    if platform == 'x' and not problems and not publish_now:
        from mc import desk_account_refs as _refs
        from mc import desk_publish_media_x as _x
        scope = _x.scope_problem(_refs.oauth_arg(acc), str(label))
        if scope:
            problems.append(scope)
    return problems


def _common(facts: list[tuple[dict, dict]], platform: str) -> list[str]:
    out = []
    for asset, f in facts:
        if f['kind'] is None:
            out.append(f'{_name(asset)} is not a picture or video {platform} can take')
    return out


def _x_problems(facts: list[tuple[dict, dict]]) -> list[str]:
    out = _common(facts, 'X')
    pictures, gifs, videos = [], [], []
    for asset, f in facts:
        if f['kind'] is None:
            continue
        if f['kind'] == 'video':
            videos.append((asset, f))
            if f['format'] not in ('mp4', 'mov'):
                out.append(f'X takes MP4 or MOV video: convert {_name(asset)} ({f["format"]}) and attach it again')
                continue
            if f['size'] > X_VIDEO_BYTES:
                out.append(f'{_name(asset)} is {_mb(f["size"])}; X takes video up to {X_VIDEO_BYTES // MB} MB')
            out.extend(_x_video_shape(asset, f))
            d = f['duration_s']
            if d is not None and d < X_VIDEO_MIN_S:
                out.append(f'{_name(asset)} is {_mins(d)} long; X needs at least {X_VIDEO_MIN_S} seconds')
            elif d is not None and d > X_VIDEO_MAX_S:
                out.append(f'{_name(asset)} is {_mins(d)} long; X takes video up to {X_VIDEO_MAX_S // 60} minutes '
                           'unless the account has X Premium')
            continue
        if f['format'] == 'gif' and (f['frames'] or 0) > 1:
            gifs.append((asset, f))
            if f['size'] > X_GIF_BYTES:
                out.append(f'{_name(asset)} is {_mb(f["size"])}; X takes an animated GIF up to {X_GIF_BYTES // MB} MB')
            out.extend(_x_gif_shape(asset, f))
            continue
        pictures.append((asset, f))
        if f['format'] not in ('jpeg', 'png', 'gif', 'webp'):
            out.append(f'X takes JPG, PNG, WebP or GIF pictures: convert {_name(asset)}')
        elif f['size'] > X_PICTURE_BYTES:
            out.append(f'{_name(asset)} is {_mb(f["size"])}; X takes pictures up to {X_PICTURE_BYTES // MB} MB')
    kinds = sum(bool(g) for g in (pictures, gifs, videos))
    if kinds > 1 or len(gifs) > 1 or len(videos) > 1:
        out.append('X takes up to 20 pictures, or one animated GIF, or one video in a post, not a mix: '
                   'remove the extra media')
    elif len(pictures) > X_MAX_PICTURES:
        out.append(f'this post has {len(pictures)} pictures; X takes up to {X_MAX_PICTURES}')
    return out


def _x_video_shape(asset: dict, f: dict) -> list[str]:
    """Frame rate, size and shape of an X video, from docs.x.com best-practices
    ("Video specifications"): 60 frames per second or less, between 32x32 and
    1280x1024, an aspect ratio between 1:3 and 3:1. That page gives the size as
    one landscape pair, but X's help center allows up to 1920x1200 (1200x1920
    portrait), and 1080p screen recordings must pass, so the cap used is the
    help center's: long side up to 1920, short side up to 1200. A value the
    file does not reveal is not checked."""
    out = []
    fps, w, h = f.get('fps'), f.get('width'), f.get('height')
    if fps is not None and round(fps, 2) > X_VIDEO_MAX_FPS:
        out.append(f'{_name(asset)} runs at {fps:.0f} frames per second; X takes video at {X_VIDEO_MAX_FPS} or fewer')
    if w and h:
        if min(w, h) < X_VIDEO_MIN_SIDE:
            out.append(f'{_name(asset)} is {w}x{h} pixels; X needs at least {X_VIDEO_MIN_SIDE}x{X_VIDEO_MIN_SIDE}')
        elif max(w, h) > X_VIDEO_MAX_LONG or min(w, h) > X_VIDEO_MAX_SHORT:
            out.append(f'{_name(asset)} is {w}x{h} pixels; X takes video up to {X_VIDEO_MAX_LONG}x{X_VIDEO_MAX_SHORT}')
        elif not X_VIDEO_MIN_RATIO <= w / h <= X_VIDEO_MAX_RATIO:
            out.append(f'{_name(asset)} is {w}x{h} pixels; X takes an aspect ratio between 1:3 and 3:1')
    return out


def _x_gif_shape(asset: dict, f: dict) -> list[str]:
    """An animated GIF's frames and size, from docs.x.com best-practices ("Animated
    GIF recommendations"): up to 350 frames, 1280x1080, 300 million pixels
    (width x height x frames)."""
    out = []
    w, h, n = f.get('width'), f.get('height'), f.get('frames') or 0
    if n > X_GIF_MAX_FRAMES:
        out.append(f'{_name(asset)} has {n} frames; X takes an animated GIF up to {X_GIF_MAX_FRAMES}')
    if w and h and (w > X_GIF_MAX_W or h > X_GIF_MAX_H):
        out.append(f'{_name(asset)} is {w}x{h} pixels; X takes an animated GIF up to {X_GIF_MAX_W}x{X_GIF_MAX_H}')
    elif w and h and w * h * n > X_GIF_MAX_PIXELS:
        out.append(f'{_name(asset)} is too large for X as an animated GIF ({w}x{h} over {n} frames)')
    return out


def _linkedin_problems(facts: list[tuple[dict, dict]]) -> list[str]:
    out = _common(facts, 'LinkedIn')
    pictures, videos = [], []
    for asset, f in facts:
        if f['kind'] == 'video':
            videos.append(asset)
            if f['format'] != 'mp4':
                out.append(f'LinkedIn takes MP4 video: convert {_name(asset)} ({f["format"]}) and attach it again')
                continue
            if f['size'] < LI_VIDEO_MIN_BYTES or f['size'] > LI_VIDEO_MAX_BYTES:
                out.append(f'{_name(asset)} is {_mb(f["size"])}; LinkedIn takes video from 75 KB to '
                           f'{LI_VIDEO_MAX_BYTES // MB} MB')
            d = f['duration_s']
            if d is not None and not LI_VIDEO_MIN_S <= d <= LI_VIDEO_MAX_S:
                out.append(f'{_name(asset)} is {_mins(d)} long; LinkedIn takes video from {LI_VIDEO_MIN_S} '
                           f'seconds to {LI_VIDEO_MAX_S // 60} minutes')
        elif f['kind'] == 'image':
            pictures.append(asset)
            if f['format'] not in ('jpeg', 'png', 'gif'):
                out.append(f'LinkedIn takes JPG, PNG or GIF pictures: convert {_name(asset)} ({f["format"]})')
                continue
            w, h = f['width'], f['height']
            if w and h and w * h >= LI_MAX_PIXELS:
                out.append(f'{_name(asset)} is {w}x{h} pixels; LinkedIn takes pictures under {LI_MAX_PIXELS:,} pixels')
            if f['format'] == 'gif' and (f['frames'] or 0) > LI_MAX_GIF_FRAMES:
                out.append(f'{_name(asset)} has {f["frames"]} frames; LinkedIn takes a GIF up to {LI_MAX_GIF_FRAMES}')
    if videos and pictures:
        out.append('LinkedIn takes one video, or pictures, in a post, not both: remove the extra media')
    elif len(videos) > 1:
        out.append('LinkedIn takes one video in a post: remove the extra videos')
    elif len(pictures) > LI_MAX_PICTURES:
        out.append(f'this post has {len(pictures)} pictures; LinkedIn takes up to {LI_MAX_PICTURES}')
    return out
