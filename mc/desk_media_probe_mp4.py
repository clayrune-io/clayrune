"""What an MP4 or MOV's video track says about itself: frame size, frame rate and
codec, read from the movie boxes (`moov/trak/...`). `mc/desk_media_probe.py`
calls this for the `mp4`/`mov` formats and puts the answers in its facts.

Header reads only, no decoder: the sample table (`stts`) says how many frames the
track has and how long each lasts, so the frame rate is frames / seconds. A
variable-frame-rate file gets its average, which is what a platform's "frames per
second" limit is checked against in practice.

Every value the file does not let us read is None, never a guess. `video_facts`
never raises.
"""
from __future__ import annotations

import struct
from typing import Any, Iterator

_MAX_STTS_ENTRIES = 200_000          # a longer table is read as "not checked", not trusted half-read


def _children(f, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(name, body start, body end) of each box directly inside [start, end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        length, kind = struct.unpack('>I4s', hdr)
        body = pos + 8
        if length == 1:
            ext = f.read(8)
            if len(ext) < 8:
                return
            (length,) = struct.unpack('>Q', ext)
            body = pos + 16
        elif length == 0:
            length = end - pos
        if length < body - pos:
            return
        yield kind, body, min(pos + length, end)
        pos += length


def _child(f, start: int, end: int, name: bytes) -> tuple[int, int] | None:
    for kind, body, stop in _children(f, start, end):
        if kind == name:
            return body, stop
    return None


def _path(f, box: tuple[int, int], *names: bytes) -> tuple[int, int] | None:
    for name in names:
        found = _child(f, box[0], box[1], name)
        if found is None:
            return None
        box = found
    return box


def _video_track(f, trak: tuple[int, int]) -> dict[str, Any] | None:
    mdia = _child(f, trak[0], trak[1], b'mdia')
    if mdia is None:
        return None
    hdlr = _child(f, mdia[0], mdia[1], b'hdlr')
    if hdlr is None:
        return None
    f.seek(hdlr[0] + 8)
    if f.read(4) != b'vide':
        return None
    out: dict[str, Any] = {'width': None, 'height': None, 'fps': None, 'codec': None}
    stbl = _path(f, mdia, b'minf', b'stbl')
    stsd = _child(f, stbl[0], stbl[1], b'stsd') if stbl else None
    if stsd:
        f.seek(stsd[0] + 4)
        (count,) = struct.unpack('>I', f.read(4))
        entry = f.read(8 + 8 + 16 + 4)             # size, type | reserved, data ref | pre-defined | width, height
        if count >= 1 and len(entry) == 36:
            out['codec'] = entry[4:8].decode('latin-1')
            out['width'], out['height'] = struct.unpack('>HH', entry[32:36])
    mdhd = _child(f, mdia[0], mdia[1], b'mdhd')
    timescale = None
    if mdhd:
        f.seek(mdhd[0])
        version = f.read(1)
        f.seek(mdhd[0] + (4 + 16 if version == b'\x01' else 4 + 8))
        raw = f.read(4)
        timescale = struct.unpack('>I', raw)[0] if len(raw) == 4 else None
    stts = _child(f, stbl[0], stbl[1], b'stts') if stbl else None
    if stts and timescale:
        f.seek(stts[0] + 4)
        (entries,) = struct.unpack('>I', f.read(4))
        if 0 < entries <= _MAX_STTS_ENTRIES:
            table = f.read(8 * entries)
            if len(table) == 8 * entries:
                frames = ticks = 0
                for count, delta in struct.iter_unpack('>II', table):
                    frames += count
                    ticks += count * delta
                if frames > 1 and ticks:
                    out['fps'] = frames / (ticks / timescale)
    tkhd = _child(f, trak[0], trak[1], b'tkhd')
    if tkhd and out['width'] is not None:
        f.seek(tkhd[0])
        version = f.read(1)
        matrix_at = tkhd[0] + (4 + 8 + 8 + 4 + 4 + 8 if version == b'\x01' else 4 + 4 + 4 + 4 + 4 + 4) + 8 + 8
        f.seek(matrix_at)
        raw = f.read(8)
        if len(raw) == 8:
            a, b = struct.unpack('>ii', raw)
            if abs(b) > abs(a):                      # a 90 or 270 degree rotation: the picture is shown turned
                out['width'], out['height'] = out['height'], out['width']
    return out


def video_facts(f, size: int) -> dict[str, Any]:
    """`{width, height, fps, codec}` of the first video track, each None when the
    file does not say. `width`/`height` are as shown (a rotated track is turned)."""
    empty: dict[str, Any] = {'width': None, 'height': None, 'fps': None, 'codec': None}
    try:
        moov = _child(f, 0, size, b'moov')
        if moov is None:
            return empty
        for kind, body, stop in _children(f, moov[0], moov[1]):
            if kind == b'trak':
                track = _video_track(f, (body, stop))
                if track is not None:
                    return track
    except (OSError, struct.error, ValueError):
        pass
    return empty
