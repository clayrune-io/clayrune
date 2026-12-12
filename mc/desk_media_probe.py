"""What a picture or video file actually is, read from its bytes.

The Desk's own asset record only knows a file's extension. A platform checks
the bytes, so approval and upload ask this module what the file is: its real
format, its pixel size, whether a GIF moves, how long an MP4/MOV runs. Nothing
here uses a third-party decoder: a header read per format, no pixels decoded.

Every field the file does not let us read is None, never a guess: a caller that
needs a number treats None as "not checked" and says so.

`probe()` never raises; an unreadable file comes back as `{'format': None,
'error': <why>}`.
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

from mc import desk_media_probe_mp4 as _mp4

_SOF = frozenset((0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF))
_HEAD = 64 * 1024


def probe(path: Path) -> dict[str, Any]:
    """`{format, kind, size, width, height, frames, duration_s, fps, video_codec, error}`.

    format: png | jpeg | gif | webp | mp4 | mov | webm | other | None (unreadable).
    kind: image | video | None. frames: GIF frame count (None for others).
    duration_s: seconds, from the MP4/MOV movie header (None for others).
    width, height, fps, video_codec: for MP4/MOV, from the video track
    (`mc/desk_media_probe_mp4.py`); None where the file does not say."""
    out: dict[str, Any] = {'format': None, 'kind': None, 'size': None, 'width': None, 'height': None,
           'frames': None, 'duration_s': None, 'fps': None, 'video_codec': None, 'error': None}
    try:
        out['size'] = path.stat().st_size
        with open(path, 'rb') as f:
            head = f.read(_HEAD)
            if head[:8] == b'\x89PNG\r\n\x1a\n':
                out.update(format='png', kind='image')
                if len(head) >= 24:
                    out['width'], out['height'] = struct.unpack('>II', head[16:24])
            elif head[:2] == b'\xff\xd8':
                out.update(format='jpeg', kind='image')
                out['width'], out['height'] = _jpeg_size(f, head)
            elif head[:6] in (b'GIF87a', b'GIF89a'):
                out.update(format='gif', kind='image')
                if len(head) >= 10:
                    out['width'], out['height'] = struct.unpack('<HH', head[6:10])
                f.seek(0)
                out['frames'] = _gif_frames(f)
            elif head[:4] == b'RIFF' and head[8:12] == b'WEBP':
                out.update(format='webp', kind='image')
            elif head[4:8] == b'ftyp':
                out.update(format='mov' if head[8:12] == b'qt  ' else 'mp4', kind='video')
                out['duration_s'] = _mp4_duration(f, out['size'])
                track = _mp4.video_facts(f, out['size'])
                out['width'], out['height'] = track['width'], track['height']
                out['fps'], out['video_codec'] = track['fps'], track['codec']
            elif head[:4] == b'\x1a\x45\xdf\xa3':
                out.update(format='webm', kind='video')
            else:
                out['format'] = 'other'
    except OSError as e:
        out['format'] = None
        out['error'] = str(e)
    return out


def _jpeg_size(f, head: bytes) -> tuple[int | None, int | None]:
    """Width and height from the first start-of-frame marker."""
    f.seek(2)
    while True:
        marker = f.read(2)
        if len(marker) < 2 or marker[0] != 0xFF:
            return None, None
        code = marker[1]
        if code == 0xFF:                       # fill byte
            f.seek(-1, 1)
            continue
        if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
            continue                           # no length
        raw = f.read(2)
        if len(raw) < 2:
            return None, None
        (length,) = struct.unpack('>H', raw)
        if code in _SOF:
            body = f.read(5)
            if len(body) < 5:
                return None, None
            height, width = struct.unpack('>HH', body[1:5])
            return width, height
        if code == 0xDA:                       # start of scan: no frame header came before it
            return None, None
        f.seek(length - 2, 1)


def _gif_frames(f) -> int | None:
    """Count image descriptors by walking the block structure."""
    data = f.read(13)
    if len(data) < 13:
        return None
    flags = data[10]
    if flags & 0x80:
        f.seek(3 * (2 << (flags & 7)), 1)
    frames = 0
    while True:
        b = f.read(1)
        if not b:
            return frames or None
        if b == b'\x3b':
            return frames
        if b == b'\x2c':
            desc = f.read(9)
            if len(desc) < 9:
                return None
            if desc[8] & 0x80:
                f.seek(3 * (2 << (desc[8] & 7)), 1)
            f.read(1)                          # LZW minimum code size
            if not _skip_sub_blocks(f):
                return None
            frames += 1
        elif b == b'\x21':
            f.read(1)                          # extension label
            if not _skip_sub_blocks(f):
                return None
        else:
            return None


def _skip_sub_blocks(f) -> bool:
    while True:
        n = f.read(1)
        if not n:
            return False
        if n[0] == 0:
            return True
        f.seek(n[0], 1)


def _mp4_duration(f, size: int) -> float | None:
    """Seconds from `moov/mvhd`. The moov box may sit before or after the media."""
    moov = _find_box(f, 0, size, b'moov')
    if moov is None:
        return None
    mvhd = _find_box(f, moov[0], moov[1], b'mvhd')
    if mvhd is None:
        return None
    f.seek(mvhd[0])
    head = f.read(32)
    if not head:
        return None
    if head[0] == 1 and len(head) >= 32:
        timescale, duration = struct.unpack('>IQ', head[20:32])
    elif len(head) >= 20:
        timescale, duration = struct.unpack('>II', head[12:20])
    else:
        return None
    return duration / timescale if timescale else None


def _find_box(f, start: int, end: int, name: bytes) -> tuple[int, int] | None:
    """(body start, body end) of the first child box called `name` in [start, end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return None
        length, kind = struct.unpack('>I4s', hdr)
        body = pos + 8
        if length == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return None
            (length,) = struct.unpack('>Q', ext)
            body = pos + 16
        elif length == 0:
            length = end - pos
        if length < body - pos:
            return None
        if kind == name:
            return body, min(pos + length, end)
        pos += length
    return None
