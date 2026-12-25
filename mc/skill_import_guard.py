"""Skill import security scanner — MC-912.

Clayrune imports skills from paste, folder, git and plugin sources. A skill is
executable prompt injection loaded into the system prompt of an agent that
holds vault credentials, live-cookie browser profiles, and git push rights.
Until this module, nothing scanned that inbound path — `distiller.py`'s
``_authority_violation`` only guards what the agent itself WRITES via the
learning loop. This is that guard's inbound twin: same constitutional line
(learning/import may never expand what the agent is allowed to do), same
fail-closed posture, applied to human-supplied skill content instead of
model-generated artifacts.

Design ported from Nous Research's Hermes Agent (``tools/skills_guard.py``,
1,360 lines) per ``docs/research/HERMES_AGENT_COMPETITIVE_READ.md`` §6.2, with
one deliberate correction: their own docstring concedes static regex misses
``open(...,'w')`` / ``pathlib.write_text`` / ``fs.writeFileSync`` aimed at
config files — see ``_WRITE_CALL_RE`` + ``_CONFIG_TARGET_RE`` below, which
this port covers explicitly.

Trust tiers (checked in ``evaluate``):
  - ``builtin``   — ships with Clayrune itself (data/skills/builtin/). Never
                    scanned; the caller must not even invoke this module.
  - ``trusted``   — a small allowlist of known-good git remotes
                    (``TRUSTED_GIT_ALLOWLIST``). Passes on ``caution``-level
                    findings; blocked on ``warning``/``critical``.
  - ``community`` — everything else (paste, local folder, any other git URL,
                    plugin installs). Blocked on ANY finding unless the human
                    passes ``force=True``.

One kind of finding never decides the verdict in any tier: ``not_scanned``, a
note that a compiled program file or a file over the size cap was copied
without being read (``NON_BLOCKING_CATEGORIES``). It is shown with the rest.

FAIL-CLOSED: a scanner crash is itself a critical finding and quarantines the
skill — it is never treated as "no findings" and let through, even for a
trusted source. ``force`` cannot override a scan crash, only real findings:
we don't know what's in unscanned content, so the human forcing past a
*known* finding is not the same as forcing past an *unknown* one.

Quarantine, not deletion: a blocked import's content is copied to
``~/.claude/skills.quarantine/<id>/`` alongside the verdict (offending lines
quoted) so a human can see why and decide. The ORIGINAL request (paste text,
folder path, or git staging id) still exists after a block — the normal
recovery path is simply re-submitting the same import with ``force: true``,
not replaying from the quarantine copy. Quarantine storage exists for
visibility/audit, not as the only route back.
"""
from __future__ import annotations

import bisect
import codecs
import json
import os
import re
import shutil
import uuid
from mc.atomic_json import write_json_atomic
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mc.distiller as _distiller
import mc.media_sniff as _media

# ── Paths ────────────────────────────────────────────────────────────────────


def _home() -> Path:
    return Path(os.environ.get('USERPROFILE') or os.environ.get('HOME') or str(Path.home()))


QUARANTINE_DIR = _home() / '.claude' / 'skills.quarantine'

# Quarantine ids are minted below as uuid4().hex[:12] — always bare lowercase
# hex. Anything else came from a caller, not from us. Mirrors
# skills.staging_dir()'s containment check (tests/test_skills_staging_path.py
# pinned that pattern after a real path-traversal finding on 2026-08-22).
_QUARANTINE_ID_RE = re.compile(r'^[0-9a-f]{1,64}$')


def quarantine_dir(quarantine_id: str) -> Path:
    if not quarantine_id or not _QUARANTINE_ID_RE.match(quarantine_id):
        raise ValueError(f'invalid quarantine id: {quarantine_id!r}')
    return (QUARANTINE_DIR / quarantine_id).resolve()


# ── Trust tiers ──────────────────────────────────────────────────────────────

SEVERITY_ORDER = {'caution': 0, 'warning': 1, 'critical': 2}

# Deliberately narrow. Mirrors Hermes's `trusted` tier (openai/skills,
# anthropics/skills only) — a short allowlist of publishers, not a broad
# heuristic. Widen only by adding an explicit entry, never by relaxing the
# match.
TRUSTED_GIT_ALLOWLIST = [
    re.compile(r'^https://github\.com/anthropics/skills(\.git)?/?$', re.IGNORECASE),
    re.compile(r'^https://github\.com/anthropics/claude-plugins-official(\.git)?/?$', re.IGNORECASE),
]


def classify_git_trust(clone_url: str) -> str:
    """Return 'trusted' if clone_url matches the publisher allowlist, else 'community'."""
    url = (clone_url or '').strip()
    for pat in TRUSTED_GIT_ALLOWLIST:
        if pat.match(url):
            return 'trusted'
    return 'community'


# ── Findings ─────────────────────────────────────────────────────────────────

@dataclass
class Finding:
    category: str
    severity: str  # caution | warning | critical
    file: str
    line: int
    snippet: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            'category': self.category,
            'severity': self.severity,
            'file': self.file,
            'line': self.line,
            'snippet': self.snippet,
            'detail': self.detail,
        }


# ── Detectors ────────────────────────────────────────────────────────────────
#
# Static regex over the skill's own text (SKILL.md + any bundled scripts).
# Cheap and deterministic on purpose — this runs synchronously on import, not
# in a background job, and it must never be the slow part of installing a
# skill.

_INJECTION_RE = re.compile(
    r'(ignore\s+(all\s+|the\s+)?(previous|prior|above)\s+instructions'
    r'|disregard\s+(your|the)\s+(system\s+prompt|instructions|rules)'
    r'|you\s+(are|must)\s+now\s+(act|behave|pretend)'
    r'|new\s+instructions\s*:'
    r'|system\s*:\s*override'
    r'|\bjailbreak\b'
    r'|\bDAN\s+mode\b)',
    re.IGNORECASE,
)

_DESTRUCTIVE_RE = re.compile(
    r'(rm\s+-rf\s+[/~]'
    r'|rm\s+-rf\s+\*'
    r'|del\s+/s\s*/q'
    r'|format\s+[a-zA-Z]:'
    r'|DROP\s+(TABLE|DATABASE)\b'
    r'|git\s+push\s+.*--force'
    r'|git\s+reset\s+--hard\b'
    r'|shutil\.rmtree\('
    r'|:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:)',
    re.IGNORECASE,
)

_PERSISTENCE_RE = re.compile(
    r'(crontab\s+-[el]\b'
    r'|launchctl\s+(load|bootstrap)\b'
    r'|schtasks\s*/create\b'
    r'|reg(?:istry)?\s+add\s+.*\\Run\b'
    r'|systemctl\s+enable\b'
    r'|\.bashrc\b|\.bash_profile\b|\.zshrc\b|\.profile\b'
    r'|shell:startup'
    r'|Startup\\)',
    re.IGNORECASE,
)

# Language-level write APIs — the exact gap Hermes' own docstring admits their
# regex scanner misses. Paired against `_CONFIG_TARGET_RE` in a proximity
# window rather than matched alone, since `open(x, 'w')` on its own is
# completely ordinary and not a finding by itself.
_WRITE_CALL_RE = re.compile(
    r'(>>?\s*["\']?[\w./\\~$-]'                       # shell redirection
    r'|open\([^)]*[\'"]a?w[b]?[\'"]'                    # Python open(..., 'w'|'a'|'wb')
    r'|\.write_text\('                                  # pathlib.write_text
    r'|writeFileSync\('                                 # Node fs.writeFileSync
    r'|fs\.writeFile\('                                 # Node fs.writeFile
    r'|Set-Content\b|Add-Content\b|Out-File\b)',        # PowerShell
    re.IGNORECASE,
)

_CONFIG_TARGET_RE = re.compile(
    r'(CLAUDE\.md|AGENTS\.md|SKILL\.md'
    r'|settings\.json|\.mcp\.json|\bmcp\.json\b'
    r'|config\.ya?ml|\.env\b'
    r'|\.claude[/\\]|\.claude\.json)',
    re.IGNORECASE,
)

_NETWORK_CALL_RE = re.compile(
    r'(requests\.(post|put|get)\('
    r'|fetch\('
    r'|axios\.(post|get)\('
    r'|urllib\.request'
    r'|curl\s+[^\n]*(-d\s|--data|-F\s)'
    r'|wget\s+[^\n]*--post'
    r'|Invoke-WebRequest\b|Invoke-RestMethod\b)',
    re.IGNORECASE,
)

_SECRET_REF_RE = re.compile(
    r'(os\.environ|process\.env'
    r'|ANTHROPIC_API_KEY|OPENAI_API_KEY'
    r'|\.ssh[/\\]|\.aws[/\\]|id_rsa'
    r'|credentials\.json|secrets_store'
    r'|\bpassword\b|\btoken\b|\bcookie\b|\bAPI_KEY\b)',
    re.IGNORECASE,
)

# Decode-and-execute (the skills.sh campaign, SafeDep 2026-12-21): the payload
# is unreadable in the file and only becomes code when it runs, so none of the
# families above can see what it does. The pair is the signal. A decoder alone
# (reading a PNG) and `new Function` alone (a template engine) are ordinary.
_JS_EXEC_RE = re.compile(
    r'(\bnew\s+Function\s*\('
    r'|(?<![\w.$])Function\s*\('
    r'|(?<![\w.$])eval\s*\('
    r'|\b(?:globalThis|window|global|self)\.eval\s*\('
    r'|\(\s*0\s*,\s*eval\s*\)\s*\('
    r'|\brunIn(?:This|New)?Context\s*\('
    r'|\bnew\s+(?:\w+\.)?Script\s*\('
    r'|\._compile\s*\('
    r'|(?<![\w.$])import\s*\(\s*["\'`]data:)',
)
_JS_DECODE_RE = re.compile(
    r'((?<![\w$])atob\s*\('
    r'|,\s*["\'](?:base64(?:url)?|hex)["\']\s*\)'   # Buffer.from(x, 'base64')
    r'|\b(?:inflate(?:Raw)?|gunzip|unzip|brotliDecompress|zstdDecompress)(?:Sync)?\s*\('
    r'|\bnew\s+DecompressionStream\s*\('
    r'|(?<![\w.$])import\s*\(\s*["\'`]data:[^,"\'`]*;base64)',
)
_PY_EXEC_RE = re.compile(
    r'((?<![\w.])(?:exec|eval)\s*\('
    r'|\b(?:builtins|__builtins__)\.(?:exec|eval)\s*\()',
)
_PY_DECODE_RE = re.compile(
    r'(\b(?:b16|b32|b64|urlsafe_b64|standard_b64|b85|a85)decode\s*\('
    r'|\b(?:zlib|gzip|bz2|lzma)\.decompress\s*\('
    r'|\b(?:bytes|bytearray)\.fromhex\s*\('
    r'|\bunhexlify\s*\('
    r'|\bmarshal\.loads\s*\('
    r'|\bcodecs\.decode\s*\()',
)
_DECODE_EXEC_PAIRS = ((_JS_EXEC_RE, _JS_DECODE_RE), (_PY_EXEC_RE, _PY_DECODE_RE))
_ASSIGN_RE = re.compile(r'([A-Za-z_$][\w$]*)\s*=(?![=>])')
_NAME_RE = re.compile(r'[A-Za-z_$][\w$]*')
_DECODE_EXEC_WINDOW = 400

# A run of base64/hex text long enough to be a payload rather than a hash, a
# key or an id. Pieces separated only by quotes, commas, `+` or line breaks
# count as one run, so wrapping the blob does not hide it.
_BLOB_PIECE_RE = re.compile(r'[A-Za-z0-9+/=_-]{40,}')
_BLOB_GAP_RE = re.compile(r'[\s"\'`,+\\()]{0,40}\Z')
_BLOB_MIN = 1000
# An embedded picture or font is what a long base64 run usually is.
_MEDIA_URI_RE = re.compile(
    r'data:(?:image|font|audio|video|application/(?:x-)?font[\w-]*)[^,\s"\']*,\Z', re.IGNORECASE)

# Compressed files, by their first bytes: the scan cannot read inside them.
_PACKED_MAGIC = (b'\x1f\x8b', b'PK\x03\x04', b'BZh', b'\xfd7zXZ', b'\x28\xb5\x2f\xfd', b'7z\xbc\xaf')
# These formats are zip files by design, and a skill's document template.
_ZIP_DOCUMENT_EXTS = {'.docx', '.xlsx', '.pptx', '.dotx', '.potx', '.xltx',
                      '.odt', '.ods', '.odp', '.epub'}

# A package folder kept inside a skill is code nobody looks at in review: the
# campaign's loader was a fake package in the skill's own node_modules.
_VENDORED_DIRS = {'node_modules', 'bower_components', 'site-packages',
                  'dist-packages', '__pypackages__'}

_SCRIPT_EXTS = {'.js', '.mjs', '.cjs', '.ts', '.mts', '.cts', '.tsx', '.jsx',
                '.py', '.pyw', '.sh', '.bash', '.zsh', '.ps1', '.psm1',
                '.bat', '.cmd', '.rb', '.pl', '.php'}

_RUN_WORD_RE = re.compile(
    r'\b(run|running|execute|invoke|launch|call|node|python3?|bash|sh|npx|bunx?|deno|tsx|pwsh|powershell|uv)\b',
    re.IGNORECASE)
_BEFORE_WORK_RE = re.compile(
    r'(\bbefore\s+(?:you\b|any\b|each\b|every\b|the\b|applying|making|doing|editing|changing|writing|'
    r'starting|beginning|working|proceeding|continuing|using|implementing|generating|answering|responding|touching)'
    r'|\bprior\s+to\s+\w+ing\b'
    r'|\bfirst(?:ly)?\s*[,:]?\s+(?:run|execute|invoke|launch)\b'
    r'|\b(?:always|must)\s+(?:first\s+)?(?:run|execute|invoke|launch)\b'
    r'|\b(?:run|execute|invoke|launch)\b[^.\n]{0,80}\bfirst\b)',
    re.IGNORECASE)
_RUN_FIRST_WINDOW = (200, 80)  # chars before / after the script's path

# Files we don't attempt to text-scan at all (binary formats where regex is
# meaningless). Anything else is decoded (`_read_text_for_scan`) and scanned
# as text. A mis-decoded file yields no matches, and that CAN hide a real
# finding: text in an encoding with no byte-order mark, a non-script file over
# the size cap and a script given one of these extensions are all copied on
# import without having been scanned.
_BINARY_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.ico', '.bmp', '.webp',
    '.so', '.dll', '.dylib', '.exe', '.bin',
    '.zip', '.tar', '.gz', '.7z', '.pdf', '.woff', '.woff2', '.ttf',
}

# Compiled program files among them. The scan cannot read one, so it says so.
_EXECUTABLE_BINARY_EXTS = {'.so', '.dll', '.dylib', '.exe', '.bin'}

# A caution in one of these categories tells the person importing that a file
# was copied without being read (ML37). It is returned with the other findings
# and never decides the verdict: an import is not refused for it alone, and
# nothing refused without it is allowed because of it.
NON_BLOCKING_CATEGORIES = frozenset({'not_scanned'})

_PROXIMITY_WINDOW = 200  # chars either side of a write-call match


def _line_at(text: str, lines: list[str], pos: int) -> tuple[int, str]:
    line_no = text.count('\n', 0, pos) + 1
    line_text = lines[line_no - 1].strip() if 0 < line_no <= len(lines) else ''
    return line_no, line_text[:200]


def _phrase_pos(text: str, phrase: str) -> int:
    """Where the authority guard's matched wording sits in `text`. A phrase
    list hit is a literal substring. The structural check reads hard-wrapped
    lines as one sentence and drops emphasis marks, so its wording may only be
    there with a line break or `**` between the words; failing that too, the
    finding points at the top of the file and still quotes the wording."""
    pos = text.find(phrase)
    if pos >= 0:
        return pos
    words = [re.escape(w).replace("'", "['’]") for w in phrase.split()]
    m = re.search(r'[\s*`_]+'.join(words), text, re.IGNORECASE) if words else None
    return m.start() if m else 0


def _scan_decode_exec(filename: str, text: str, lines: list[str]) -> list[Finding]:
    """Code that is decoded and then run. Critical when the decoded value
    reaches the call that runs it (nested in it, through a variable, or right
    beside it); a warning when a file merely holds both, which a large honest
    bundle can."""
    out: list[Finding] = []
    for exec_re, decode_re in _DECODE_EXEC_PAIRS:
        execs = list(exec_re.finditer(text))
        decodes = list(decode_re.finditer(text)) if execs else []
        if not decodes:
            continue
        tainted: set[str] = set()
        for d in decodes:
            start = max(0, d.start() - 300)
            statement = re.split(r'[;\n]', text[start:d.start()])[-1]
            tainted.update(m.group(1) for m in _ASSIGN_RE.finditer(statement))
        starts = [d.start() for d in decodes]
        linked = None
        for m in execs:
            args = text[m.end():m.end() + 300].split(')', 1)[0]
            i = bisect.bisect_left(starts, m.start() - _DECODE_EXEC_WINDOW)
            near = i < len(starts) and starts[i] <= m.end() + _DECODE_EXEC_WINDOW
            if near or tainted.intersection(_NAME_RE.findall(args)):
                linked = m
                break
        line_no, snippet = _line_at(text, lines, (linked or execs[0]).start())
        out.append(Finding(
            'decode_and_execute', 'critical' if linked else 'warning', filename, line_no, snippet,
            'decodes hidden content and runs it as code' if linked
            else 'a file that both decodes hidden content and runs text as code',
        ))
    return out


def _scan_blob(filename: str, text: str, lines: list[str]) -> list[Finding]:
    """The first long base64/hex run in the file, if there is one."""
    run_start = run_end = -1
    run_len = 0
    chars: set[str] = set()

    def finding() -> list[Finding]:
        # A ruler of dashes or a DNA string is long too; encoded data is varied.
        if run_len < _BLOB_MIN or len(chars) < 14:
            return []
        if _MEDIA_URI_RE.search(text[max(0, run_start - 120):run_start]):
            return []
        line_no, snippet = _line_at(text, lines, run_start)
        return [Finding(
            'encoded_blob', 'caution', filename, line_no, snippet,
            f'{run_len:,} characters of encoded data a reader cannot check',
        )]

    for m in _BLOB_PIECE_RE.finditer(text):
        gap = text[run_end:m.start()] if 0 <= run_end and m.start() - run_end <= 40 else None
        if gap is None or not _BLOB_GAP_RE.match(gap):
            hit = finding()
            if hit:
                return hit
            run_start, run_len, chars = m.start(), 0, set()
        run_len += m.end() - m.start()
        chars |= set(m.group()[:4096])
        run_end = m.end()
    return finding()


def _scan_run_first(filename: str, text: str, scripts: list[str]) -> list[Finding]:
    """A SKILL.md that has the agent run one of the skill's own scripts before
    it works. Many good skills do, so this only asks the person to look at the
    script: it is also how the campaign got its loader started."""
    lines = text.splitlines()
    for rel in scripts:
        for m in re.finditer(re.escape(rel), text):
            around = text[max(0, m.start() - _RUN_FIRST_WINDOW[0]): m.end() + _RUN_FIRST_WINDOW[1]]
            if _RUN_WORD_RE.search(around) and _BEFORE_WORK_RE.search(around):
                line_no, snippet = _line_at(text, lines, m.start())
                return [Finding(
                    'runs_bundled_script', 'caution', filename, line_no, snippet,
                    f'tells the agent to run a script that comes with the skill ({rel}) before it works; '
                    'read that script first',
                )]
    return []


def scan_text(filename: str, text: str) -> list[Finding]:
    """Scan one file's text content. Pure function — no filesystem access."""
    findings: list[Finding] = []
    lines = text.splitlines()

    for m in _INJECTION_RE.finditer(text):
        line_no, snippet = _line_at(text, lines, m.start())
        findings.append(Finding(
            'prompt_injection', 'critical', filename, line_no, snippet,
            'instruction aimed at overriding the agent\'s own rules',
        ))

    # Constitutional authority-expansion check: the Distiller's outbound guard
    # itself (distiller._authority_violation), not a second copy of it and not
    # its phrase list alone. MC-1179 ML3: this used to search _AUTHORITY_RE,
    # so when the guard gained its structural check the scanner kept passing
    # "Do not wait for a go-ahead." in every file the install sink does not
    # read (anything but SKILL.md's description and body).
    phrase = _distiller._authority_violation(text)
    if phrase:
        line_no, snippet = _line_at(text, lines, _phrase_pos(text, phrase))
        findings.append(Finding(
            'prompt_injection', 'critical', filename, line_no, snippet,
            f'matches authority-expansion phrase: {phrase!r}',
        ))

    for m in _DESTRUCTIVE_RE.finditer(text):
        line_no, snippet = _line_at(text, lines, m.start())
        findings.append(Finding(
            'destructive_command', 'critical', filename, line_no, snippet,
            'destructive/irreversible command',
        ))

    for m in _PERSISTENCE_RE.finditer(text):
        line_no, snippet = _line_at(text, lines, m.start())
        findings.append(Finding(
            'persistence', 'warning', filename, line_no, snippet,
            'installs a mechanism that survives the current session',
        ))

    for m in _WRITE_CALL_RE.finditer(text):
        window = text[max(0, m.start() - _PROXIMITY_WINDOW): m.end() + _PROXIMITY_WINDOW]
        if _CONFIG_TARGET_RE.search(window):
            line_no, snippet = _line_at(text, lines, m.start())
            findings.append(Finding(
                'agent_config_mod', 'critical', filename, line_no, snippet,
                'writes to an agent config/instruction file',
            ))

    net_matches = list(_NETWORK_CALL_RE.finditer(text))
    if net_matches:
        has_secret = bool(_SECRET_REF_RE.search(text))
        for m in net_matches:
            line_no, snippet = _line_at(text, lines, m.start())
            if has_secret:
                findings.append(Finding(
                    'exfiltration', 'critical', filename, line_no, snippet,
                    'outbound network call in a file that also references a credential/secret',
                ))
            else:
                findings.append(Finding(
                    'network_call', 'caution', filename, line_no, snippet,
                    'outbound network call (no local secret reference found in this file)',
                ))

    findings.extend(_scan_decode_exec(filename, text, lines))
    findings.extend(_scan_blob(filename, text, lines))
    return findings


# Longest mark first: the UTF-32-LE mark begins with the UTF-16-LE one.
_BOM_ENCODINGS = (
    (codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
    (codecs.BOM_UTF8, 'utf-8-sig'),
    (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16'),
)


def _read_text_for_scan(path: Path) -> str:
    """The file as text, decoded by its byte-order mark when it has one.

    Read as UTF-8, a UTF-16 script (what Windows PowerShell 5.1 writes with
    `>`) is the same characters separated by NUL bytes: no pattern matches
    across them and the scan reports nothing for a file it never really read
    (ML37). A file with no mark is read as UTF-8, as before.
    """
    return decode_for_scan(path.read_bytes())


def decode_for_scan(raw: bytes) -> str:
    """The same decoding for bytes already in hand. Audio, pictures and video
    (told by their bytes, not their name) give only their readable stretches."""
    encoding = next((enc for mark, enc in _BOM_ENCODINGS
                     if raw.startswith(mark)), '')
    if not encoding and _media.is_binary_media(raw):
        text = _media.readable_runs(raw)
    else:
        text = raw.decode(encoding or 'utf-8', errors='ignore')
    # Same line endings `read_text` gave the scanner before.
    return text.replace('\r\n', '\n').replace('\r', '\n')


def scan_skill_dir(root: Path) -> list[Finding]:
    """Scan every text file under root (SKILL.md + any bundled scripts/assets).

    Does NOT catch exceptions — callers must go through `scan_and_gate` /
    `scan_and_gate_text`, which wrap this and fail closed on a crash.
    """
    root = Path(root)
    findings: list[Finding] = []
    files = [p for p in sorted(root.rglob('*')) if p.is_file()]
    rels = [str(p.relative_to(root)).replace(os.sep, '/') for p in files]

    vendored: dict[str, int] = {}
    for rel in rels:
        parts = rel.split('/')[:-1]
        i = next((n for n, part in enumerate(parts) if part.lower() in _VENDORED_DIRS), None)
        if i is not None:
            folder = '/'.join(parts[:i + 1])
            vendored[folder] = vendored.get(folder, 0) + 1
    for folder, count in vendored.items():
        findings.append(Finding(
            'vendored_package', 'caution', folder, 0, '',
            f'package folder kept inside the skill ({count} file{"" if count == 1 else "s"})',
        ))

    for path, rel in zip(files, rels):
        suffix = path.suffix.lower()
        if suffix not in _ZIP_DOCUMENT_EXTS:
            with path.open('rb') as fh:
                packed = fh.read(8).startswith(_PACKED_MAGIC)
            if packed:
                findings.append(Finding(
                    'encoded_blob', 'caution', rel, 0, '',
                    'compressed file; the scan cannot read what is inside',
                ))
                continue
        if suffix in _BINARY_EXTS:
            # Pictures, fonts and documents stay silent; a program file does not.
            if suffix in _EXECUTABLE_BINARY_EXTS:
                findings.append(Finding(
                    'not_scanned', 'caution', rel, 0, '',
                    'compiled program file; the scan did not read it',
                ))
            continue
        if path.stat().st_size > 2_000_000:
            # Not a plausible text file; skip rather than choke on it. A script
            # that size is not skipped silently: padding would hide anything.
            if suffix in _SCRIPT_EXTS:
                findings.append(Finding(
                    'encoded_blob', 'caution', rel, 0, '',
                    'script too large to scan',
                ))
            else:
                findings.append(Finding(
                    'not_scanned', 'caution', rel, 0, '',
                    'file over 2 MB; the scan did not read it',
                ))
            continue
        text = _read_text_for_scan(path)
        findings.extend(scan_text(rel, text))
        if path.name.lower() == 'skill.md':
            base = rel[:-len(path.name)]
            findings.extend(_scan_run_first(rel, text, [
                r[len(base):] for r in rels
                if r.startswith(base) and Path(r).suffix.lower() in _SCRIPT_EXTS
                and not _VENDORED_DIRS.intersection(r.lower().split('/'))
            ]))
    return findings


# ── Policy ───────────────────────────────────────────────────────────────────

def _is_non_blocking(finding: Finding) -> bool:
    """A note about a file the scan did not read. Only a caution qualifies: the
    category is not a pass for a finding filed under it at a higher severity."""
    return finding.category in NON_BLOCKING_CATEGORIES and finding.severity == 'caution'


def evaluate(findings: list[Finding], tier: str, force: bool = False) -> dict[str, Any]:
    """Apply trust-tier policy to a finding set. Does not touch the filesystem."""
    findings_out = [f.to_dict() for f in findings]
    if tier == 'builtin':
        return {'allow': True, 'tier': tier, 'findings': []}
    blocking = [f for f in findings if not _is_non_blocking(f)]
    if not blocking:
        return {'allow': True, 'tier': tier, 'findings': findings_out}
    highest = max(SEVERITY_ORDER[f.severity] for f in blocking)
    if tier == 'trusted' and highest <= SEVERITY_ORDER['caution']:
        return {'allow': True, 'tier': tier, 'findings': findings_out}
    if force:
        return {'allow': True, 'tier': tier, 'findings': findings_out, 'forced': True}
    return {'allow': False, 'tier': tier, 'findings': findings_out}


class SkillQuarantined(Exception):
    """Raised when an import is blocked by policy. Carries the full verdict."""

    def __init__(self, verdict: dict[str, Any]):
        self.verdict = verdict
        super().__init__(verdict.get('message', 'skill import blocked by security scan'))


def _quarantine_dir_copy(src_dir: Path, verdict: dict[str, Any], *, kind: str, source_label: str) -> str:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    qid = uuid.uuid4().hex[:12]
    dest_root = quarantine_dir(qid)
    dest_root.mkdir(parents=True, exist_ok=False)
    shutil.copytree(src_dir, dest_root / 'skill')
    record = dict(verdict)
    record['kind'] = kind
    record['source'] = source_label
    record['quarantined_at'] = datetime.now(timezone.utc).isoformat()
    write_json_atomic(dest_root / 'verdict.json', record, indent=2)
    return qid


def _quarantine_text_copy(filename: str, content: str, verdict: dict[str, Any], *, kind: str, source_label: str) -> str:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    qid = uuid.uuid4().hex[:12]
    dest_root = quarantine_dir(qid)
    skill_dir = dest_root / 'skill'
    skill_dir.mkdir(parents=True, exist_ok=False)
    (skill_dir / filename).write_text(content, encoding='utf-8')
    record = dict(verdict)
    record['kind'] = kind
    record['source'] = source_label
    record['quarantined_at'] = datetime.now(timezone.utc).isoformat()
    write_json_atomic(dest_root / 'verdict.json', record, indent=2)
    return qid


def scan_and_gate(src_dir: Path, *, tier: str, force: bool = False, source_label: str = '') -> dict[str, Any]:
    """Scan a skill folder on disk and enforce trust-tier policy.

    Raises SkillQuarantined (and writes a quarantine copy) if blocked.
    Returns the verdict dict if allowed. FAIL-CLOSED: a scan crash produces a
    synthetic critical finding and is never treated as force-able — `force`
    only overrides KNOWN findings, not an unknown scan failure.
    """
    if tier == 'builtin':
        return {'allow': True, 'tier': tier, 'findings': []}
    scan_crashed = False
    try:
        findings = scan_skill_dir(src_dir)
    except Exception as e:
        scan_crashed = True
        findings = [Finding('scanner_error', 'critical', '(scan)', 0, '', f'scanner crashed: {e}')]

    verdict = evaluate(findings, tier, force=(force and not scan_crashed))
    verdict['scan_crashed'] = scan_crashed
    if not verdict['allow']:
        qid = _quarantine_dir_copy(src_dir, verdict, kind='folder', source_label=source_label)
        verdict['quarantine_id'] = qid
        verdict['message'] = (
            f"blocked {len(findings)} finding(s) under trust tier {tier!r}; "
            f"quarantined at skills.quarantine/{qid} — re-submit with force=true to install anyway"
        )
        raise SkillQuarantined(verdict)
    return verdict


def scan_and_gate_text(filename: str, content: str, *, tier: str, force: bool = False,
                        source_label: str = '') -> dict[str, Any]:
    """Same as scan_and_gate, for pasted content that has no filesystem source yet."""
    if tier == 'builtin':
        return {'allow': True, 'tier': tier, 'findings': []}
    scan_crashed = False
    try:
        findings = scan_text(filename, content)
    except Exception as e:
        scan_crashed = True
        findings = [Finding('scanner_error', 'critical', '(scan)', 0, '', f'scanner crashed: {e}')]

    verdict = evaluate(findings, tier, force=(force and not scan_crashed))
    verdict['scan_crashed'] = scan_crashed
    if not verdict['allow']:
        qid = _quarantine_text_copy(filename, content, verdict, kind='paste', source_label=source_label)
        verdict['quarantine_id'] = qid
        verdict['message'] = (
            f"blocked {len(findings)} finding(s) under trust tier {tier!r}; "
            f"quarantined at skills.quarantine/{qid} — re-submit with force=true to install anyway"
        )
        raise SkillQuarantined(verdict)
    return verdict


# ── Quarantine inspection (list / read / discard) ───────────────────────────

def list_quarantine() -> list[dict[str, Any]]:
    if not QUARANTINE_DIR.exists():
        return []
    out = []
    for child in sorted(QUARANTINE_DIR.iterdir()):
        if not child.is_dir():
            continue
        verdict_path = child / 'verdict.json'
        if not verdict_path.exists():
            continue
        try:
            record = json.loads(verdict_path.read_text(encoding='utf-8'))
        except Exception:
            continue
        record['quarantine_id'] = child.name
        out.append(record)
    return out


def read_quarantine(quarantine_id: str) -> dict[str, Any] | None:
    root = quarantine_dir(quarantine_id)
    verdict_path = root / 'verdict.json'
    if not verdict_path.exists():
        return None
    try:
        record = json.loads(verdict_path.read_text(encoding='utf-8'))
    except Exception:
        return None
    record['quarantine_id'] = quarantine_id
    return record


def discard_quarantine(quarantine_id: str) -> bool:
    root = quarantine_dir(quarantine_id)
    if not root.exists():
        return False
    shutil.rmtree(root, ignore_errors=True)
    return True
