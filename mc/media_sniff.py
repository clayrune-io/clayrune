"""What a skill scanner should read in an audio, picture or video file (MC-1294).

One skill's sound effects cost the import scan 34 s: megabytes of compressed
audio were decoded as text and run through every pattern. A media file is
recognised by its bytes, never by its name, so a script renamed to `.mp3` is
still read in full.

A media header alone is not proof that nothing inside can run (`ID3=0;eval(..)`
is valid JavaScript), so a media file is not dropped whole: its stretches of
readable text are still scanned. Compressed sound and pictures hold almost
none, so this costs next to nothing.
"""
from __future__ import annotations

import re

_MAGIC = (b'ID3', b'OggS', b'fLaC', b'RIFF', b'FORM', b'MThd', b'\x89PNG',
          b'\xff\xd8\xff', b'GIF8', b'\x1aE\xdf\xa3')
# 8 bytes: shorter runs turn up by chance in compressed data by the thousand.
_TEXT_RUN_RE = re.compile(rb'[\t\r\n\x20-\x7e]{8,}')


def is_binary_media(raw: bytes) -> bool:
    """True for bytes that open like a media file AND are not plain text."""
    mpeg_frame = len(raw) > 1 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0
    if not (mpeg_frame or raw.startswith(_MAGIC) or raw[4:8] == b'ftyp'):
        return False
    if b'\x00' in raw:
        return True
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return True
    return False


def readable_runs(raw: bytes) -> str:
    """The text stretches of a binary file, each on the line it has in the file."""
    out: list[str] = []
    pos = 0
    for m in _TEXT_RUN_RE.finditer(raw):
        out.append('\n' * raw.count(b'\n', pos, m.start()) or ' ')
        out.append(m.group().decode('ascii'))
        pos = m.end()
    return ''.join(out)
