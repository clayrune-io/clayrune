"""Re-encode the SAME approved picture or video after a platform refused the file
(MC-1254).

The approval binds the exact bytes of each attached file. This module keeps that
chain: it reads the attached file, refuses unless its hash is the approved one,
and encodes those very bytes into a plainer form both X and LinkedIn take. The
attached file and the approval stamp are never touched; only what is uploaded
differs. Nothing is cut: a video or GIF too long for the platform is not
trimmed, it is refused.

`apply()` does nothing unless `desk_send_recovery` says this version's last
upload was refused for its file.
"""
from __future__ import annotations

import hashlib
import io
import tempfile
from dataclasses import replace
from pathlib import Path

from mc import addons
from mc import desk_media_probe as _probe
from mc import desk_send_recovery as _recovery
from mc import desk_stitch as _stitch
from mc.desk_publish_media import MediaFile, MediaUploadError

MAX_PICTURE_SIDE = 4096
MAX_PICTURE_BYTES = 5 * 1024 * 1024         # X's limit; LinkedIn states none
MAX_GIF_BYTES = 15 * 1024 * 1024
MAX_GIF_SIDE = (1280, 1080)
MAX_GIF_FRAMES = 250                        # LinkedIn's limit, the lower of the two
MAX_VIDEO_BYTES = 500 * 1024 * 1024
MAX_VIDEO_FPS = 60


def apply(version: dict, files: list[MediaFile]) -> list[MediaFile]:
    """The files to upload for this attempt."""
    if not files or not _recovery.wants_refit(version):
        return files
    out_dir = Path(tempfile.gettempdir()) / 'clayrune-desk-refit'
    out_dir.mkdir(parents=True, exist_ok=True)
    return [_refit(mf, out_dir) for mf in files]


def _refit(mf: MediaFile, out_dir: Path) -> MediaFile:
    try:
        data = mf.path.read_bytes()
    except OSError as e:
        raise MediaUploadError(f'{mf.name} cannot be read ({e})') from e
    if hashlib.sha256(data).hexdigest() != mf.approved_sha:
        raise MediaUploadError(f'{mf.name} was changed after it was approved: approve the post again')
    stem = out_dir / mf.approved_sha
    if mf.kind == 'video':
        out = _video(mf, data, stem)
    elif mf.facts.get('format') == 'gif' and (mf.facts.get('frames') or 0) > 1:
        out = _gif(mf, data, stem)
    else:
        out = _picture(mf, data, stem)
    facts = _probe.probe(out)
    if facts.get('format') is None or facts.get('kind') != mf.kind:
        raise MediaUploadError(f'{mf.name} could not be re-encoded: replace the file and approve the post again')
    return replace(mf, path=out, facts=facts, approved_sha=hashlib.sha256(out.read_bytes()).hexdigest())


def _failed(mf: MediaFile, why: object) -> MediaUploadError:
    return MediaUploadError(f'{mf.name} could not be re-encoded ({why}): replace the file and approve the post again')


def _picture(mf: MediaFile, data: bytes, stem: Path) -> Path:
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as source:
            im = ImageOps.exif_transpose(source)
            alpha = im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info)
            im = im.convert('RGBA' if alpha else 'RGB')
        side = MAX_PICTURE_SIDE
        while True:
            im.thumbnail((side, side))
            buf = io.BytesIO()
            if alpha:
                im.save(buf, format='PNG', optimize=True)
            else:
                im.save(buf, format='JPEG', quality=90)
            if buf.tell() <= MAX_PICTURE_BYTES or side <= 640:
                break
            side = int(side * 0.75)
        if buf.tell() > MAX_PICTURE_BYTES:
            raise _failed(mf, 'it stays over 5 MB')
        out = stem.with_suffix('.png' if alpha else '.jpg')
        out.write_bytes(buf.getvalue())
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise _failed(mf, e) from e
    return out


def _gif(mf: MediaFile, data: bytes, stem: Path) -> Path:
    from PIL import Image, ImageSequence
    try:
        with Image.open(io.BytesIO(data)) as source:
            frames, durations = [], []
            for frame in ImageSequence.Iterator(source):
                if len(frames) >= MAX_GIF_FRAMES:
                    raise _failed(mf, f'it has more than {MAX_GIF_FRAMES} frames')
                durations.append(frame.info.get('duration', 100))
                small = frame.convert('RGBA')
                small.thumbnail(MAX_GIF_SIDE)
                frames.append(small)
            loop = source.info.get('loop', 0)
        out = stem.with_suffix('.gif')
        frames[0].save(out, format='GIF', save_all=True, append_images=frames[1:],
                       duration=durations, loop=loop, disposal=2)
        if out.stat().st_size > MAX_GIF_BYTES:
            raise _failed(mf, 'it stays over 15 MB')
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise _failed(mf, e) from e
    return out


def video_command(ffmpeg: str, src: str, out: str, *, fps: float | None) -> list[str]:
    """H.264 High / AAC in MP4, even sides, inside 1920x1200 either way up."""
    scale = ("scale=w='if(gte(iw,ih),min(1920,iw),min(1200,iw))':h='if(gte(iw,ih),min(1200,ih),min(1920,ih))'"
             ':force_original_aspect_ratio=decrease:force_divisible_by=2')
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-i', src, '-map', '0:v:0', '-map', '0:a:0?',
           '-vf', scale, '-c:v', 'libx264', '-profile:v', 'high', '-pix_fmt', 'yuv420p', '-preset', 'medium',
           '-crf', '20', '-c:a', 'aac', '-b:a', '128k', '-ac', '2', '-movflags', '+faststart']
    if fps is not None and fps > MAX_VIDEO_FPS:
        cmd += ['-r', str(MAX_VIDEO_FPS)]
    return [*cmd, out]


def _video(mf: MediaFile, data: bytes, stem: Path) -> Path:
    ffmpeg = _stitch.ffmpeg_path()
    if ffmpeg is None:
        _stitch.request_ffmpeg(f'{mf.name} has to be re-encoded before an approved post can go out')
        error = MediaUploadError(f'{mf.name} has to be re-encoded and ffmpeg is not approved yet')
        error.code = 'ffmpeg'
        raise error
    src = stem.with_suffix('.source')
    out = stem.with_suffix('.mp4')
    try:
        src.write_bytes(data)          # the bytes just checked, not the file as it is by now
        with addons.hold('ffmpeg', 'desk post re-encode'):
            code, tail = _stitch.run_ffmpeg(video_command(ffmpeg, str(src), str(out), fps=mf.facts.get('fps')))
        if code != 0 or not out.is_file():
            raise _failed(mf, f'ffmpeg exited {code}: {tail.strip()[-200:]}')
        if out.stat().st_size > MAX_VIDEO_BYTES:
            raise _failed(mf, 'it stays over 500 MB')
    except OSError as e:
        raise _failed(mf, e) from e
    finally:
        src.unlink(missing_ok=True)
    return out
