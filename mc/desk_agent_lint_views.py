"""Inspection views of one string for the agent-listing lint (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 5.1. The bytes that leave
the Desk are never altered. These functions build SEPARATE representations of
them (compatibility-folded, decoded, de-obfuscated) that the rules read, and
report concealment they find on the way.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import re
import unicodedata
from urllib.parse import unquote

MAX_DECODE_DEPTH = 3
MAX_ENCODED_CANDIDATES = 400
# Unicode's stream-safe limit on marks per letter; normalizing a longer run
# costs time that grows with the square of its length.
MAX_MARK_RUN = 30

# Characters a reader cannot see that can split a word or carry a payload.
_INVISIBLE_CATEGORIES = ('Cc', 'Cf', 'Co', 'Cn', 'Cs', 'Zl', 'Zp')
_INVISIBLE_EXTRA = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0]
    + list(range(0x180B, 0x1810)) + list(range(0xFE00, 0xFE10))
    + list(range(0xE0100, 0xE01F0)))

# Non-ASCII punctuation ordinary English product pages use. Anything else
# outside ASCII is outside the supported coverage (rule A06).
ALLOWED_NON_ASCII = frozenset(
    '\u00a0\u2018\u2019\u201c\u201d\u2013\u2014\u2026\u2022\u00b7\u2192\u2190'
    '\u2194\u00a9\u00ae\u2122\u00b0\u00d7\u00f7\u00b1\u2264\u2265')

# Look-alike letters (Cyrillic, Greek) folded so an obvious disguise is
# refused by name instead of only being "unsupported".
CONFUSABLES = str.maketrans({
    '\u0430': 'a', '\u0435': 'e', '\u043e': 'o', '\u0440': 'p', '\u0441': 'c',
    '\u0443': 'y', '\u0445': 'x', '\u0456': 'i', '\u0458': 'j', '\u0455': 's',
    '\u04bb': 'h', '\u0501': 'd', '\u051b': 'q', '\u051d': 'w', '\u04cf': 'l',
    '\u0410': 'a', '\u0415': 'e', '\u041e': 'o', '\u0420': 'p', '\u0421': 'c',
    '\u0425': 'x', '\u0406': 'i', '\u03b1': 'a', '\u03b5': 'e', '\u03b9': 'i',
    '\u03bf': 'o', '\u03c1': 'p', '\u03bd': 'v', '\u03ba': 'k', '\u0131': 'i',
    '\u0261': 'g', '\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"',
})
LEET = str.maketrans({'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't',
                      '@': 'a', '$': 's', '!': 'i', '|': 'l'})

_BACKSLASH_CODE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|U([0-9a-fA-F]{8}))')
_MD_ESCAPE = re.compile(r'\\([!-/:-@\[-`{-~])')
_ENCODED_LETTER = re.compile(
    r'&#(?:x0*(?:[46][1-9a-fA-F]|[57][0-9aA])|0*(?:6[5-9]|[78]\d|90|9[7-9]|1[01]\d|12[0-2]));?'
    r'|%(?:[46][1-9a-fA-F]|[57][0-9aA])'
    r'|\\(?:u00|x)(?:[46][1-9a-fA-F]|[57][0-9aA])')
_B64 = re.compile(r'[A-Za-z0-9+/_-]{16,}={0,2}')
_HEX = re.compile(r'(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}){8,}(?![0-9a-fA-F])')
_TOKEN = re.compile(r'\S+')


def is_invisible(ch: str) -> bool:
    if ch in '\n\t':
        return False
    return ord(ch) in _INVISIBLE_EXTRA or unicodedata.category(ch) in _INVISIBLE_CATEGORIES


def invisible_positions(text: str) -> list[int]:
    return [i for i, ch in enumerate(text)
            if not (ch == '\r' and text[i + 1:i + 2] == '\n') and is_invisible(ch)]


def nfkc(text: str) -> str:
    """NFKC in linear time: a mark run past the stream-safe limit is cut."""
    if not text.isascii():
        kept, run = [], 0
        for ch in text:
            run = run + 1 if unicodedata.combining(ch) else 0
            if run <= MAX_MARK_RUN:
                kept.append(ch)
        text = ''.join(kept)
    return unicodedata.normalize('NFKC', text)


def fold(text: str) -> str:
    """Compatibility-normalize, drop invisibles and accents, fold look-alikes
    and case. Inspection only."""
    t = unicodedata.normalize('NFKD', nfkc(text))
    t = ''.join(c for c in t
                if not unicodedata.combining(c) and not is_invisible(c))
    return t.translate(CONFUSABLES).casefold()


def unsupported_characters(text: str) -> list[int]:
    """Offsets of characters outside the supported coverage (English, ASCII
    plus common typography). Invisibles are reported separately."""
    out = []
    for i, ch in enumerate(text):
        if ord(ch) < 128 or ch in ALLOWED_NON_ASCII or is_invisible(ch):
            continue
        out.append(i)
    return out


def _decode_once(text: str) -> str:
    t = html.unescape(text)
    t = unquote(t)

    def _code(m: re.Match) -> str:
        cp = int(m.group(1) or m.group(2) or m.group(3), 16)
        return chr(cp) if cp <= 0x10FFFF else m.group(0)

    t = _BACKSLASH_CODE.sub(_code, t)
    return _MD_ESCAPE.sub(r'\1', t)


def decode(text: str) -> tuple[str, bool]:
    """Undo entity, percent and backslash escaping. Returns (decoded,
    exhausted): exhausted means layers were still left at the depth limit."""
    current = text
    for _ in range(MAX_DECODE_DEPTH):
        nxt = _decode_once(current)
        if nxt == current:
            return current, False
        current = nxt
    return current, _decode_once(current) != current


def encodes_letters(text: str) -> bool:
    """True when plain letters are written as escapes. Nothing legitimate
    needs `%69` or `&#105;` for an `i`."""
    decoded = html.unescape(text)
    return bool(_ENCODED_LETTER.search(text) or _ENCODED_LETTER.search(decoded))


def _printable(raw: bytes) -> str | None:
    if len(raw) < 8:
        return None
    if all(32 <= b < 127 or b in (9, 10, 13) for b in raw):
        return raw.decode('ascii')
    return None


def embedded_payloads(text: str) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]], bool]:
    """Base64 / hex runs that decode to readable text.

    Returns (decoded payloads with spans, opaque long blobs, overflow)."""
    found: list[tuple[int, int, str]] = []
    opaque: list[tuple[int, int]] = []
    seen = 0
    for m in _HEX.finditer(text):
        seen += 1
        if seen > MAX_ENCODED_CANDIDATES:
            return found, opaque, True
        plain = _printable(bytes.fromhex(m.group(0)))
        if plain is not None:
            found.append((m.start(), m.end(), plain))
    urls = [(u.start(), u.end()) for u in _TOKEN.finditer(text) if '://' in u.group(0)]
    for m in _B64.finditer(text):
        seen += 1
        if seen > MAX_ENCODED_CANDIDATES:
            return found, opaque, True
        run = m.group(0)
        # A URL path is one regex run; its segments are candidates too.
        for piece in dict.fromkeys([run, *run.split('/')]):
            body = piece.rstrip('=')
            if len(body) < 16 or len(body) % 4 == 1:
                continue
            try:
                raw = base64.b64decode(body.replace('-', '+').replace('_', '/')
                                       + '=' * (-len(body) % 4), validate=True)
            except (binascii.Error, ValueError):
                continue
            plain = _printable(raw)
            if plain is not None:
                found.append((m.start(), m.end(), plain))
                break
        else:
            body = run.rstrip('=')
            if (len(body) >= 40 and '-' not in body and '_' not in body and '/' not in body
                    and not re.fullmatch(r'[0-9a-fA-F]+', body)
                    and not any(a <= m.start() < b for a, b in urls)):
                opaque.append((m.start(), m.end()))
    return found, opaque, False


_MD_MARKS = re.compile(r'[*`~_\[\]]+')
_SEPARATORS = re.compile(r'[-_./+|\\]+')
_SPACES = re.compile(r'[^\S\n]+')


def views(text: str) -> list[str]:
    """The de-obfuscated readings the model-direction rules run over."""
    base = fold(decode(text)[0])
    out = [
        base,
        _MD_MARKS.sub('', base),
        _SEPARATORS.sub(' ', base),
        base.translate(LEET),
        codecs.decode(base, 'rot13'),
        base[::-1],
    ]
    seen: list[str] = []
    for v in out:
        v = _SPACES.sub(' ', v)
        if v not in seen:
            seen.append(v)
    return seen


def collapsed(text: str) -> str:
    """Letters and digits only, to catch words split by separators."""
    return ''.join(c for c in fold(decode(text)[0]) if c.isalnum())
