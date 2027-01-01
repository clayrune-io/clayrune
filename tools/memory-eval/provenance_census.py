"""Provenance census: how much of a memory vault is a volatile claim (MC-916 U0).

`docs/MEMORY_PROVENANCE_SPEC.md` labels a memory statement that asserts a
present state of the system ("abc123 is local only", "scribe_enabled=true",
"the server needs a restart") because it can stop being true without anyone
editing the note. Before anything is labelled, this tool answers two
questions the spec leaves to measurement (section 15, row U0):

  * how many units and sentences of each corpus the classifier flags, by
    claim class (section 1.3's table, recounted with a real lexicon);
  * whether the classifier is precise enough to put a label on what it flags:
    a seeded sample of flagged sentences is written as a grading sheet, a
    person fills it in, and `--score` reports precision against the gate.

It also prints section 10's listing: the volatile lines of the curated
`MEMORY.md` index, which no read-time renderer can reach.

    python tools/memory-eval/provenance_census.py                 # the census table
    python tools/memory-eval/provenance_census.py --index         # curated-index listing
    python tools/memory-eval/provenance_census.py --sample 50 --seed 916 \
        --unflagged 30 --sheet <path>                             # draw a grading sheet
    python tools/memory-eval/provenance_census.py --score <path>  # precision from a filled sheet

READ-ONLY. Nothing is written into the memory directory, and an output path
inside it is refused. No model is called. A grading sheet, a JSON report and
the index listing quote the operator's memory: keep them out of any commit
(the default output directory, `data/memory-eval/`, is gitignored).

The lexicon is the block between the LEXICON BEGIN and LEXICON END markers.
It has no dependency on the rest of this file, so `mc/memory_claims.py` (U1)
can lift it whole. Its hash is stamped on every sheet, so a precision figure
names the exact lexicon it was measured on.

Never imports `server` (see _harness.py).
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import random
import re
import sys
from pathlib import Path
from typing import Iterable, List, NamedTuple, Optional, Pattern, Sequence

# ── LEXICON BEGIN ────────────────────────────────────────────────────────────
# Spec section 4. A sentence is VOLATILE when it asserts a present state of
# the system that could have changed since. Every rule below is one readable
# line: a class, a name, a pattern, and (some) an anchor the sentence must
# also contain. Patterns are case-SENSITIVE unless wrapped in (?i:...): a
# case-insensitive `ON\b` matched the word "on" and flagged 67% of the archive
# in the first census (spec 1.3). Lower-case on/off is a value only directly
# after a state predicate and before the end of its clause (_ONOFF_LC).

CLASSES = ('config', 'vcs', 'runtime', 'install', 'account', 'deploy')


class Rule(NamedTuple):
    cls: str
    name: str
    pattern: Pattern
    anchor: Optional[Pattern]


class Hit(NamedTuple):
    cls: str
    rule: str
    start: int
    end: int


# "on"/"off" as a VALUE: only when the clause ends there. "is on the list",
# "on master", "on branch X" all fail this lookahead.
_ONOFF_LC = (r'(?:on|off)(?=\s*(?:$|[,.;:)\]]|by default\b|and\b|but\b|again\b'
             r'|now\b|since\b|globally\b|everywhere\b))')

# Present-tense state predicates (spec 4.2), used after a named config key.
_AUX = r'(?:is|are|stays|remains|left|now|currently|still|set to|defaults? to)'

_VALUE = (r'(?:(?i:true|false|enabled|disabled|unset|null|none)\b'
          r'|\d+(?:\.\d+)?\b|ON\b|OFF\b|' + _ONOFF_LC + r')')

# A commit id: 7 to 40 hex characters with at least one digit and one letter.
_SHA = r'\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b'

_VCS_ANCHOR = re.compile(
    _SHA + r'|(?i:\b(?:branch|commits?|master|main|origin|merged?|push(?:ed)?'
    r'|worktree|HEAD|PR|repo|rebased?)\b)')

_RUNTIME_ANCHOR = re.compile(
    r'(?i:\b(?:server|daemon|process|tunnel|cloudflared|scheduler|watcher|poller'
    r'|worker|chromium|pane|session|job|service|bot|instance|pid\s*\d+'
    r'|port\s*\d+)\b)|:\d{4,5}\b')

# "live" as a predicate: the clause ends there or a function word follows.
# "not live bug" and "a LIVE session" name a thing and assert nothing.
_LIVE_TAIL = (r'(?=\s*(?:$|[,.;:)(\]]|[-\u2013\u2014](?:\s|$)|(?i:on|in|at|for|and|but|or|since|behind'
              r'|now|yet|to|with|as|again|today|everywhere|globally|there|here|after|before'
              r'|until|via|from|by)\b))')

# A date straight after the word makes it an event ("shipped & live
# 2026-06-03"), which is history and stays durable (spec 4.2).
_NOT_DATED = r'(?!\s*(?:\(|(?i:on|as of)\s+)?\d{4}-\d\d-\d\d)'

# A state written as a bare tag after its sentence ("... summaries. OFF;").
# The sentence splitter joins it back on, or it is too short to be read.
STATE_TAG = re.compile(r'^(?:ON|OFF|LIVE)[.;,]?$')

_VERSION_ANCHOR = re.compile(
    r'(?i:\b(?:cli|version|release|package|plugin|sdk|apk|build|installer'
    r'|codex|claude|gemini|qwen|node|python|npm|playwright|chromium)\b)')


def _rx(pattern: str) -> Pattern:
    return re.compile(pattern)


_RULES: Sequence[Rule] = (
    # config — generic flag wording, no registry key needed
    Rule('config', 'default_onoff', _rx(r'\b(?i:default|live)(?:-(?i:on|off)\b|[ :]+(?:ON|OFF)\b)'), None),
    Rule('config', 'flag_state', _rx(
        r'\b(?i:flag|toggle|setting|kill[- ]switch)\s+(?i:is|stays|remains|now|currently|still|left)\s+'
        r'(?:(?i:still|now|currently)\s+)?(?:ON\b|OFF\b|(?i:enabled|disabled)\b|' + _ONOFF_LC + r')'), None),

    # config — terse tags, the way a curated index writes state: "(ON, 30min)",
    # "... summaries. OFF", "on by default", "X is the default runtime"
    Rule('config', 'caps_tag', _rx(
        r'(?:(?:^|[.;:(,]\s*|\s[-\u2013\u2014]\s)'
        r'|\b(?i:is|are|now|still|stays|remains|currently|left|kept)\s+)'
        r'(?:ON|OFF)(?=\s*(?:$|[;.,)]))'), None),
    Rule('config', 'by_default', _rx(
        r'(?<![\w-])(?:ON|OFF|on|off|(?i:enabled|disabled))\s+by\s+default\b'), None),
    Rule('config', 'is_default', _rx(
        r'\b(?i:is|are|stays|remains)\s+(?i:now\s+|still\s+|currently\s+|already\s+)?the\s+default\b'),
        None),

    # vcs — branch/commit state, never the event (spec 4.2)
    Rule('vcs', 'local_only', _rx(r'\b(?i:local|branch)[- ](?i:only)\b'), _VCS_ANCHOR),
    Rule('vcs', 'unpushed', _rx(r'\b(?i:un-?pushed|unmerged|uncommitted)\b'), None),
    Rule('vcs', 'not_pushed', _rx(
        r"(?i:\b(?:not|never|isn't|aren't|hasn't|haven't)\s+(?:yet\s+)?(?:been\s+)?"
        r'(?:pushed|merged|committed|landed|rebased)\b)'), _VCS_ANCHOR),
    Rule('vcs', 'ahead_behind', _rx(r'\b\d+\s+(?i:commits?\s+)?(?i:ahead|behind)\b'), _VCS_ANCHOR),
    Rule('vcs', 'push_pending', _rx(
        r'(?i:\b(?:awaiting|pending|needs?|waiting (?:for|on)|ready (?:to|for))\s+'
        r'(?:a\s+|the\s+)?(?:push|merge|rebase)\b'
        r'|\b(?:push|merge)\s+(?:is\s+)?(?:still\s+)?(?:pending|blocked|held|outstanding|half-done)\b)'), None),
    Rule('vcs', 'is_merged', _rx(
        r'(?i:\b(?:is|are|now|already|still)\s+(?:now\s+|already\s+|still\s+)?'
        r'(?:merged|pushed|landed|in sync with origin|on (?:origin/)?master|on origin\b'
        r'|up[- ]to[- ]date with (?:origin|master))\b)'), _VCS_ANCHOR),
    Rule('vcs', 'tree_state', _rx(
        r'(?i:\bworking tree\s+(?:is\s+)?(?:still\s+)?(?:clean|dirty)\b'
        r'|\bunresolved\s+(?:merge\s+)?conflicts?\b|\bmid-merge\b'
        r'|\bmerge\s+(?:is\s+)?(?:left\s+)?(?:half-done|in progress|unfinished)\b)'), None),
    Rule('vcs', 'on_branch', _rx(
        r'(?i:\b(?:sits|lives|stays|remains|parked|is|are|left)\s+(?:only\s+)?on\s+'
        r'(?:its\s+own\s+|a\s+|the\s+|own\s+)?(?:feature\s+)?branch\b)'), None),

    # runtime — what is running right now
    Rule('runtime', 'is_running', _rx(
        r'(?i:\b(?:is|are|still|currently|now)\s+(?:still\s+|currently\s+|now\s+|already\s+|not\s+)?'
        r'(?:running|up(?!\s+to\b|-to)|down(?!\s+to\b)|dead|hung|stuck|alive|listening|stopped'
        r'|offline|online|crashed|paused|unreachable|unresponsive)\b)'), _RUNTIME_ANCHOR),
    Rule('runtime', 'old_code', _rx(r'(?i:\brunning\s+(?:the\s+)?(?:old|stale|outdated|new)\s+code\b)'), None),
    Rule('runtime', 'restart_needed', _rx(
        r'(?i:\b(?:needs?|requires?|awaiting|awaits|pending)\s+(?:a\s+|the\s+|one\s+)?'
        r'(?:server\s+|full\s+|hard\s+)?restart\b'
        r'|\brestart\s+(?:is\s+)?(?:still\s+)?(?:needed|required|pending|outstanding|owed)\b'
        r"|\b(?:not|hasn't|has not|haven't)\s+(?:yet\s+)?(?:been\s+)?restarted\b"
        r'|\b(?:takes? effect|live|active|applies)\s+(?:only\s+)?(?:after|on|at)\s+'
        r'(?:the\s+|a\s+)?(?:next\s+)?(?:server\s+)?restart\b)'), None),
    Rule('runtime', 'holds_lock', _rx(
        r'(?i:\b(?:holds?|holding)\s+(?:the\s+|a\s+)?(?:lock|port|file handle)\b)'), _RUNTIME_ANCHOR),
    Rule('runtime', 'listening_on', _rx(r'(?i:\b(?:listening|bound)\s+on\s+(?:port\s+)?:?\d{2,5}\b)'), None),

    # install — what is on the machine, and at which version
    Rule('install', 'installed', _rx(
        r"(?i:\b(?:is|are|isn't|aren't|not|now|already|still|currently)\s+"
        r'(?:not\s+|now\s+|already\s+|currently\s+|yet\s+)?(?:installed|uninstalled)\b)'), None),
    Rule('install', 'version_is', _rx(
        r'(?i:\b(?:is|are|now|currently|still)\s+(?:(?:now|currently|still|at|on|running)\s+){0,2}'
        r'(?:v\d+(?:\.\d+)+|\d+\.\d+\.\d+)\b(?!\s*(?:ms|s|kb|mb|gb|x)\b|%)'
        r'|\b(?:installed|current)\s+version\s+(?:is|=|:)\s*v?\d+(?:\.\d+)+)'), _VERSION_ANCHOR),
    Rule('install', 'tool_missing', _rx(
        r'(?i:\b(?:playwright|node_modules|chromium|ffmpeg|cloudflared|pyright'
        r'|[\w.@/-]+\s+(?:cli|plugin|package|module|binary|extension|dependency))\s+'
        r'(?:is|are|looks?)\s+(?:still\s+|now\s+|not\s+)?'
        r'(?:missing|absent|present|available|unavailable|outdated|up to date|not found|retired|removed)\b)'), None),

    # account — credentials, sign-ins, allowances
    Rule('account', 'credential_state', _rx(
        r'(?i:\b(?:token|credentials?|api key|app password|password|cookies?|login|oauth'
        r'|allowance|quota|credits?|subscription|trial|certificate'
        r'|(?:usage|weekly|daily|rate|session|5-hour)\s+limit)\s+'
        r'(?:(?:is|are|has|have|now|still|currently|already)\s+){0,2}'
        r'(?:expired|dead|revoked|invalid|exhausted|depleted|used up|rate[- ]limited|capped'
        r'|lapsed|reached|hit)\b)'), None),
    Rule('account', 'signed_in', _rx(
        r"(?i:\b(?:is|are|isn't|aren't|not|already|still|currently|stays|remains|now)\s+"
        r'(?:signed|logged)[ -](?:in|out)\b)'), None),
    Rule('account', 'vault_locked', _rx(
        r'(?i:\bvault\s+(?:(?:is|stays|still|remains|currently|now)\s+){0,2}(?:locked|unlocked)\b)'), None),
    Rule('account', 'account_state', _rx(
        r'(?i:\b(?:account|profile|membership|enrollment)\s+(?:is|are)\s+(?:still\s+|now\s+)?'
        r'(?:suspended|banned|locked|flagged|restricted|verified|approved|active|pending|under review)\b)'), None),

    # deploy — what is released, live, or waiting on a store
    Rule('deploy', 'latest_version', _rx(
        r'(?i:\bv?\d+\.\d+(?:\.\d+)*\b[^.;]{0,20}?\b(?:is|are)\s+(?:the\s+|now\s+the\s+|still\s+the\s+)?'
        r'(?:latest|current|newest|live)\b'
        r'|\b(?:latest|newest)\s+(?:release|version|build|tag|apk|installer)\s+(?:is|=|:)\s)'), None),
    Rule('deploy', 'is_deployed', _rx(
        r"(?i:\b(?:is|are|now|currently|still|already|not yet|not|isn't|aren't)\s+"
        r'(?:yet\s+|now\s+|already\s+|still\s+)?'
        r'(?:(?:deployed|published|released|in production)\b(?!-)|live\b' + _LIVE_TAIL + r')'
        r"|\b(?:not yet|not|isn't|aren't|hasn't)\s+(?:been\s+)?shipped\b"
        r'|\b(?:unreleased|undeployed|unpublished)\b)'), None),
    # terse tags: "backend LIVE (abc1234)", "note-taker (live)", "merged + live".
    # `_(live)_` is an archive entry's status marker, not a claim.
    Rule('deploy', 'caps_live', _rx(
        r'(?<![Ww]ent )(?<![Gg]oes )(?<![Gg]o )(?<!GO )(?<!going )(?<!gone )(?<!tested )'
        r'(?<!verified )(?<!confirmed )(?<!checked )\bLIVE\b' + _LIVE_TAIL + _NOT_DATED), None),
    Rule('deploy', 'paren_live', _rx(
        r'(?<!_)\((?i:live|now live|live now|not live)(?:[,;][^)]{0,24})?\)(?!_)'), None),
    Rule('deploy', 'and_live', _rx(
        r'\b(?i:merged|shipped|deployed|pushed|landed|released)\s*(?:\+|&|(?i:and))\s*(?i:live)\b'
        + _LIVE_TAIL + _NOT_DATED), None),
    Rule('deploy', 'site_shows', _rx(
        r'(?i:\b(?:site|homepage|landing page|clayrune\.(?:io|com|dev|ai)|store listing|listing'
        r'|download link|release page)\s+(?:(?:still|currently|now)\s+)?'
        r'(?:shows?|serves?|points? to|links? to|returns?|404s)\b)'), None),
    Rule('deploy', 'in_review', _rx(
        r"(?i:\b(?:awaiting|pending|blocked on|stuck in|waiting (?:on|for)|in|under)\s+"
        r"(?:(?:external|beta|apple(?:'s)?|google(?:'s)?|app store|play store|play|testflight|app)\s+){1,3}"
        r'(?:review|approval)\b)'), None),
)


def config_rules(config_keys: Iterable[str]) -> List[Rule]:
    """Rules for named config keys. The key list is INJECTED (spec 4.4) so the
    lexicon tracks the code's own registry. One-word keys ("port") are left
    out: they are ordinary words in prose."""
    keys = sorted({k for k in config_keys if '_' in k}, key=lambda k: (-len(k), k))
    if not keys:
        return []
    key = r'(?<![\w-])[`"\']?(?:' + '|'.join(re.escape(k) for k in keys) + r')[`"\']?'
    return [
        Rule('config', 'key_eq', _rx(key + r'\s*=\s*[`"\']?[\w.-]+'), None),
        Rule('config', 'key_colon', _rx(
            key + r'\s*:\s*[`"\']?(?:(?i:true|false|null)\b|\d+\b|ON\b|OFF\b|"[^"]*")'), None),
        Rule('config', 'key_state', _rx(
            key + r'(?:\s*\([^)]{0,30}\))?\s+(?i:' + _AUX + r')(?:\s+(?i:' + _AUX + r'))?\s+[`"\']?'
            + _VALUE), None),
        Rule('config', 'key_bare', _rx(key + r'\W{1,3}(?:ON|OFF)\b'), None),
    ]


# A match is not an assertion of present state when one of these comes just
# before it: a condition, a modal, a purpose, or a generic ("any branch that
# is not pushed"). Spec 4.2 wants a present-tense or unqualified predicate.
_HEDGE = re.compile(
    r"(?i:\b(?:if|when|whenever|unless|until|once|whether|while|in case|so that"
    r"|would|should|must|could|might|may|will|shall|won't|to be|ensure[sd]?"
    r"|make sure|verif(?:y|ies)|assum\w+|expect\w*|want\w*|where|whose|any|every"
    r"|each)\b)")
_HEDGE_WINDOW = 60

# A state told as history is not a present state.
_PAST = re.compile(r'(?i:\b(?:was|were|had|been|used to|previously|formerly|at the time)\b)')
_PAST_WINDOW = 30
# ... and so is one the sentence dates right after the predicate:
# "commit abc1234, unpushed at the time".
_PAST_AFTER = re.compile(r'(?i:\s*,?\s*(?:at the time|back then|at that point|when (?:this was )?written)\b)')

_QUOTES = '"\u201c\u201d'


def _asserted(sentence: str, start: int, end: int) -> bool:
    # A tag joined on after a full stop ("... every reply. OFF") opens its own
    # clause: nothing in the sentence before it qualifies it.
    own_clause = sentence[start] in '.!?' or sentence[:start].rstrip()[-1:] in ('.', '!', '?')
    if not own_clause:
        if _HEDGE.search(sentence, max(0, start - _HEDGE_WINDOW), start):
            return False
        if _PAST.search(sentence, max(0, start - _PAST_WINDOW), start):
            return False
    if _PAST_AFTER.match(sentence, end):
        return False
    # Inside a double-quoted span: somebody's words, not this note's claim.
    if sum(sentence.count(q, 0, start) for q in _QUOTES) % 2 == 1:
        return False
    return True


def classify(sentence: str, key_rules: Sequence[Rule] = ()) -> List[Hit]:
    """Every volatile-claim hit in one sentence, in rule order; [] when the
    sentence is durable. Pure. `key_rules` is `config_rules(<registry keys>)`."""
    text = sentence.strip()
    if not text or text.endswith('?'):
        return []
    hits: List[Hit] = []
    rules: Sequence[Rule] = (list(key_rules) if '_' in text else []) + list(_RULES)
    for rule in rules:
        if rule.anchor is not None and not rule.anchor.search(text):
            continue
        for m in rule.pattern.finditer(text):
            if _asserted(text, m.start(), m.end()):
                hits.append(Hit(rule.cls, rule.name, m.start(), m.end()))
                break
    return hits


def primary_class(hits: Sequence[Hit]) -> Optional[str]:
    """The one class a sentence is filed under: the first in CLASSES order."""
    found = {h.cls for h in hits}
    for cls in CLASSES:
        if cls in found:
            return cls
    return None

# ── LEXICON END ──────────────────────────────────────────────────────────────


GRADING_RULE = ('A flagged sentence is correct if it asserts a present state of '
                'this system that could have changed since.')
GATE = 0.9
CLASS_FLOOR = 5          # sample at least this many claims of each class
CONTEXT_CAP = 1500       # characters of unit context on a grading sheet
MIN_SENTENCE_CHARS = 15

INDEX_FILE = 'MEMORY.md'
ARCHIVE_FILE = 'MEMORY_ARCHIVE.md'
SESSION_LOG_FILE = 'SESSION_LOG.md'
CORPORA = ('archive', 'session_log', 'index', 'topic', 'mint', 'position')
CORPUS_LABEL = {
    'archive': '`MEMORY_ARCHIVE.md` entries',
    'session_log': '`SESSION_LOG.md` entries',
    'index': '`MEMORY.md` index bullets',
    'topic': 'topic notes (non-mint, non-position)',
    'mint': '`mint_*` notes',
    'position': '`position_*` notes',
}


def lexicon_hash() -> str:
    """sha256 of this file's lexicon block, so a sheet names what it measured."""
    src = Path(__file__).read_text(encoding='utf-8')
    begin = src.index('# ── LEXICON BEGIN')
    end = src.index('# ── LEXICON END')
    return hashlib.sha256(src[begin:end].encode('utf-8')).hexdigest()[:16]


# ── config-key registry, read from source without importing it ──────────────

def _string_constants(nodes) -> List[str]:
    return [n.value for n in nodes
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def config_keys_from_source(repo_root: Path) -> List[str]:
    """Config keys the server knows: the editable-key set plus the defaults
    dict. Parsed, not imported, so no blueprint or `server` is loaded. A
    missing or unparsable file contributes nothing."""
    keys: set = set()
    for rel, name in (('mc/blueprints/settings_routes.py', '_CONFIG_EDITABLE_KEYS'),
                      ('server.py', 'defaults')):
        path = repo_root / rel
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError) as e:
            print(f'[provenance-census] config keys: could not read {rel}: {e}',
                  file=sys.stderr)
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == name for t in node.targets)):
                continue
            if isinstance(node.value, (ast.Set, ast.List, ast.Tuple)):
                keys.update(_string_constants(node.value.elts))
            elif isinstance(node.value, ast.Dict):
                keys.update(_string_constants(k for k in node.value.keys if k is not None))
    return sorted(keys)


# ── reading the vault ───────────────────────────────────────────────────────

class Unit(NamedTuple):
    corpus: str
    name: str          # file name; plus the ordinal of an entry or the line of a bullet
    date: str
    text: str          # what is classified
    context: str       # what a grader reads
    line: int          # 1-based line in the file (index and entry corpora)


_FENCE = re.compile(r'```.*?```', re.S)
_COMMENT = re.compile(r'<!--.*?-->', re.S)
_SENT_SPLIT = re.compile(
    r'(?<=[.!?])\s+(?=[A-Z0-9`\[("\'*_>-])|;\s+|\s*\n\s*|\s+\|\|\s+|\s+_why:_\s+')
_LEAD = re.compile(r'^(?:[-*+>]\s+|#{1,6}\s+|\d+\.\s+)+')
_TABLE_RULE = re.compile(r'^\|?[\s:|-]+\|?$')
_MINT_HEADER = re.compile(r'^\*\*(?:Trigger|Date|Artifact):\*\*')
_ENTRY_START = re.compile(r'^- \[')
_ENTRY = re.compile(
    r'^- \[(?P<date>\d{4}-\d{2}-\d{2})[^\]]*\]\s*'
    r'(?:\*\*(?P<title>.*?)\*\*\s*(?:_\([^)]*\)_\s*)?(?:\u2014|\u2013|-)\s+)?(?P<body>.*)$', re.S)
_ISO_DATE = re.compile(r'\b(\d{4}-\d{2}-\d{2})')
_FM_KEY = re.compile(r'^([A-Za-z_]+):\s*(.*)$')
# Frontmatter values that are the note's own statements. `expires_when` is a
# condition and `triggers` a keyword list: neither is a claim.
_FM_CLAIM_KEYS = ('description', 'subject', 'position', 'reason')


def split_sentences(text: str) -> List[str]:
    """Sentences of a unit, in order, deduped. Fenced code is not prose."""
    text = _COMMENT.sub(' ', _FENCE.sub(' ', text))
    out: List[str] = []
    seen = set()
    kept = False               # was the piece just before this one kept
    for piece in _SENT_SPLIT.split(text):
        s = _LEAD.sub('', piece.strip())
        s = re.sub(r'\s+', ' ', s).strip()
        if kept and STATE_TAG.match(s):
            # "... to short summaries. OFF; don't re-enable": the tag is the
            # claim, about the sentence before it. Alone it is too short to keep.
            joined = out[-1] + (' ' if out[-1][-1] in '.!?;:,' else '; ') + s
            kept = False
            if joined not in seen:
                seen.add(joined)
                out[-1] = joined
            continue
        kept = not (len(s) < MIN_SENTENCE_CHARS or _TABLE_RULE.match(s)
                    or _MINT_HEADER.match(s) or len(s.split()) < 3 or s in seen)
        if not kept:
            continue
        seen.add(s)
        out.append(s)
    return out


def _read(path: Path) -> str:
    return path.read_bytes().decode('utf-8', errors='replace')


def _entries(path: Path, corpus: str) -> List[Unit]:
    """`- [date] **task** _(status)_ — summary` entries. A line that does not
    open an entry continues the one above it. The bold task title is the
    prompt that started the session, not a claim, so it is not classified."""
    units: List[Unit] = []
    current: List[str] = []
    start = 0

    def flush():
        if not current:
            return
        raw = '\n'.join(current)
        m = _ENTRY.match(raw)
        date = m.group('date') if m else ''
        body = m.group('body') if m else raw[2:]
        if m and m.group('title') is None and body.startswith('**') and '**' not in body[2:]:
            body = ''      # a title cut at its first line break: all prompt, no summary
        units.append(Unit(corpus, f'{path.name}#{len(units) + 1}', date, body,
                          raw[:CONTEXT_CAP], start))

    for n, line in enumerate(_read(path).splitlines(), 1):
        if _ENTRY_START.match(line):
            flush()
            current, start = [line], n
        elif current and not line.startswith(('## ', '<!--')):
            current.append(line)
    flush()
    return units


def _index_bullets(path: Path) -> List[Unit]:
    units = []
    for n, line in enumerate(_read(path).splitlines(), 1):
        if line.startswith('- '):
            m = _ISO_DATE.search(line)
            units.append(Unit('index', f'{path.name}:L{n}', m.group(1) if m else '',
                              line[2:], line, n))
    return units


def _note(path: Path, corpus: str) -> Unit:
    raw = _read(path)
    front, body = '', raw
    if raw.startswith('---'):
        end = raw.find('\n---', 3)
        if end != -1:
            front, body = raw[3:end], raw[end + 4:]
    claims = []
    for line in front.splitlines():
        m = _FM_KEY.match(line)
        if m and m.group(1) in _FM_CLAIM_KEYS:
            claims.append(m.group(2).strip().strip('"\'').replace('\\"', '"'))
    # A mint's description is a cut-off copy of its own body.
    if corpus == 'mint' and body.strip():
        claims = []
    date = _ISO_DATE.search(front)
    text = '\n'.join(claims + [body])
    return Unit(corpus, path.name, date.group(1) if date else '', text,
                text.strip()[:CONTEXT_CAP], 0)


def read_vault(memory_dir: Path) -> List[Unit]:
    """Every unit of every corpus, in a fixed order. Opens files for reading
    only."""
    memory_dir = Path(memory_dir)
    if not memory_dir.is_dir():
        raise SystemExit(f'no memory directory at {memory_dir}. Nothing was measured.')
    units: List[Unit] = []
    if (memory_dir / ARCHIVE_FILE).is_file():
        units += _entries(memory_dir / ARCHIVE_FILE, 'archive')
    if (memory_dir / SESSION_LOG_FILE).is_file():
        units += _entries(memory_dir / SESSION_LOG_FILE, 'session_log')
    if (memory_dir / INDEX_FILE).is_file():
        units += _index_bullets(memory_dir / INDEX_FILE)
    reserved = {INDEX_FILE, ARCHIVE_FILE, SESSION_LOG_FILE}
    for path in sorted(memory_dir.glob('*.md'), key=lambda p: p.name):
        if path.name in reserved:
            continue
        corpus = ('mint' if path.name.startswith('mint_')
                  else 'position' if path.name.startswith('position_') else 'topic')
        units.append(_note(path, corpus))
    return units


# ── census ──────────────────────────────────────────────────────────────────

class Claim(NamedTuple):
    id: str
    corpus: str
    unit: str
    date: str
    line: int
    sentence: str
    context: str
    cls: Optional[str]          # primary class, None when unflagged
    classes: tuple
    rules: tuple


def _claim_id(corpus: str, sentence: str) -> str:
    return hashlib.sha1(f'{corpus}\0{sentence}'.encode('utf-8')).hexdigest()[:12]


def claims_of(units: Sequence[Unit], key_rules: Sequence[Rule]) -> List[Claim]:
    out = []
    for u in units:
        for s in split_sentences(u.text):
            hits = classify(s, key_rules)
            classes = tuple(c for c in CLASSES if any(h.cls == c for h in hits))
            out.append(Claim(_claim_id(u.corpus, s), u.corpus, u.name, u.date, u.line,
                             s, u.context, primary_class(hits), classes,
                             tuple(f'{h.cls}.{h.rule}' for h in hits)))
    return out


def census(units: Sequence[Unit], claims: Sequence[Claim]) -> dict:
    """Counts only: no memory text. Unit-level matches spec 1.3's table (a
    unit counts once if any sentence is flagged); sentence-level is new. A
    sentence or unit in two classes is counted under both."""
    rows = {}
    for corpus in CORPORA:
        mine = [c for c in claims if c.corpus == corpus]
        flagged = [c for c in mine if c.cls]
        units_in = {u.name for u in units if u.corpus == corpus}
        rows[corpus] = {
            'units': len(units_in),
            'units_flagged': len({c.unit for c in flagged}),
            'sentences': len(mine),
            'sentences_flagged': len(flagged),
            'units_by_class': {k: len({c.unit for c in flagged if k in c.classes})
                               for k in CLASSES},
            'sentences_by_class': {k: sum(1 for c in flagged if k in c.classes)
                                   for k in CLASSES},
        }
    return rows


def _share(part: int, whole: int) -> str:
    return f'{100 * part / whole:.0f}%' if whole else 'n/a'


def render_census(rows: dict) -> str:
    out = ['| corpus | units | flagged volatile | share | sentences | flagged | share |',
           '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for corpus in CORPORA:
        r = rows[corpus]
        out.append(f"| {CORPUS_LABEL[corpus]} | {r['units']:,} | {r['units_flagged']:,} | "
                   f"{_share(r['units_flagged'], r['units'])} | {r['sentences']:,} | "
                   f"{r['sentences_flagged']:,} | "
                   f"{_share(r['sentences_flagged'], r['sentences'])} |")
    for level, key in (('units', 'units_by_class'), ('sentences', 'sentences_by_class')):
        out += ['', f'Flagged {level} by claim class (one in two classes counts in both):', '',
                '| corpus | ' + ' | '.join(CLASSES) + ' |',
                '| --- | ' + ' | '.join('---:' for _ in CLASSES) + ' |']
        for corpus in CORPORA:
            out.append(f'| {CORPUS_LABEL[corpus]} | '
                       + ' | '.join(f'{rows[corpus][key][k]:,}' for k in CLASSES) + ' |')
    return '\n'.join(out)


# ── the curated-index listing (spec section 10) ─────────────────────────────

def index_listing(claims: Sequence[Claim]) -> List[dict]:
    """Volatile lines of the always-loaded index, for a person to fix."""
    lines: dict = {}
    for c in claims:
        if c.corpus != 'index' or not c.cls:
            continue
        row = lines.setdefault(c.line, {'line': c.line, 'classes': [], 'rules': [],
                                        'text': c.context})
        row['classes'] += [k for k in c.classes if k not in row['classes']]
        row['rules'] += [r for r in c.rules if r not in row['rules']]
    return [lines[n] for n in sorted(lines)]


def render_index_listing(listing: Sequence[dict], bullets: int) -> str:
    out = [f'{len(listing)} of {bullets} index bullets carry a volatile claim. '
           'Nothing rewrites them: a person checks each against the live source.']
    for row in listing:
        out.append(f"L{row['line']} [{', '.join(row['classes'])}] {row['text']}")
    return '\n'.join(out)


# ── the grading sheet ───────────────────────────────────────────────────────

def _norm(sentence: str) -> str:
    return re.sub(r'\s+', ' ', sentence).strip().casefold()


def _unique(claims: Iterable[Claim], excluded: set) -> List[Claim]:
    """One claim per distinct sentence (the archive holds the same summary as
    a live entry and again as its reconciled one), minus `excluded`."""
    seen = set(excluded)
    out = []
    for c in claims:
        k = _norm(c.sentence)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def _allocate(pool_sizes: dict, n: int, floor: int) -> dict:
    """How many to draw per class: `floor` each where the class has that many,
    the rest in proportion to what is left (largest remainder)."""
    take = {k: min(floor, size) for k, size in pool_sizes.items()}
    while sum(take.values()) > n:                       # n smaller than the floors
        k = max(take, key=lambda c: (take[c], c))
        take[k] -= 1
    left = n - sum(take.values())
    spare = {k: pool_sizes[k] - take[k] for k in pool_sizes}
    total = sum(spare.values())
    if left <= 0 or total <= 0:
        return take
    left = min(left, total)
    quota = {k: left * spare[k] / total for k in spare}
    for k in quota:
        take[k] += int(quota[k])
    rest = left - sum(int(q) for q in quota.values())
    for k in sorted(quota, key=lambda c: (-(quota[c] - int(quota[c])), c)):
        if rest <= 0:
            break
        if take[k] < pool_sizes[k]:
            take[k] += 1
            rest -= 1
    return take


def excluded_keys(sheet_paths: Iterable[Path]) -> set:
    """Sentences on earlier sheets. A lexicon revised against a graded sample
    must be measured on claims that sample did not contain."""
    keys = set()
    for p in sheet_paths:
        sheet = json.loads(Path(p).read_text(encoding='utf-8'))
        for row in sheet.get('claims', []) + sheet.get('unflagged', []):
            keys.add(_norm(row['sentence']))
    return keys


def draw_sheet(claims: Sequence[Claim], n: int, seed: int, unflagged_n: int = 0,
               floor: int = CLASS_FLOOR, excluded: Optional[set] = None) -> dict:
    """A grading sheet: `n` flagged claims stratified by class, and
    `unflagged_n` unflagged sentences for the recall read. Same vault, same
    lexicon, same arguments: byte-identical sheet."""
    excluded = excluded or set()
    rng = random.Random(seed)
    flagged = _unique((c for c in claims if c.cls), excluded)
    pools = {k: sorted((c for c in flagged if c.cls == k), key=lambda c: c.id)
             for k in CLASSES}
    take = _allocate({k: len(v) for k, v in pools.items()}, n, floor)
    picked: List[Claim] = []
    for k in CLASSES:
        picked += rng.sample(pools[k], take[k])
    rng.shuffle(picked)            # a grader should not see one class in a run

    plain = sorted(_unique((c for c in claims if not c.cls), excluded),
                   key=lambda c: c.id)
    unflagged = rng.sample(plain, min(unflagged_n, len(plain)))

    def row(c: Claim, flagged_row: bool) -> dict:
        r: dict = {'id': c.id, 'corpus': c.corpus, 'unit': c.unit, 'date': c.date}
        if flagged_row:
            r.update({'class': c.cls, 'rules': list(c.rules)})
        r.update({'sentence': c.sentence, 'context': c.context, 'grade': None, 'note': ''})
        return r

    return {
        'meta': {
            'tool': 'provenance_census', 'lexicon': lexicon_hash(), 'seed': seed,
            'grading_rule': GRADING_RULE,
            'grades': {'claims': ['correct', 'incorrect'],
                       'unflagged': ['volatile', 'durable']},
            'population': {k: len(v) for k, v in pools.items()},
            'allocation': take,
            'excluded_sentences': len(excluded),
        },
        'claims': [row(c, True) for c in picked],
        'unflagged': [row(c, False) for c in unflagged],
    }


def newly_flagged(claims: Sequence[Claim], baseline_path: Path, config_keys: Sequence[str]):
    """The flagged claims an EARLIER copy of this file does not flag, plus
    every unflagged one, and that copy's lexicon hash. A revised lexicon is
    graded twice: on everything it flags, and on what only its new rules
    added, so a weak new rule cannot hide behind the old ones."""
    spec = importlib.util.spec_from_file_location('provenance_census_baseline', baseline_path)
    if spec is None or spec.loader is None:
        raise SystemExit(f'cannot load a baseline lexicon from {baseline_path}.')
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    old_rules = old.config_rules(config_keys)
    kept = [c for c in claims if not c.cls or not old.classify(c.sentence, old_rules)]
    return kept, old.lexicon_hash()


# ── scoring ─────────────────────────────────────────────────────────────────

class SheetNotGraded(SystemExit):
    """A sheet with blank or unknown grades has no precision."""


_FLAGGED_GRADES = {'correct': True, 'c': True, 'incorrect': False, 'i': False}
_UNFLAGGED_GRADES = {'volatile': True, 'v': True, 'durable': False, 'd': False}


def _graded(rows: Sequence[dict], table: dict, what: str) -> List[bool]:
    out, bad = [], []
    for r in rows:
        g = str(r.get('grade') or '').strip().casefold()
        if g in table:
            out.append(table[g])
        else:
            bad.append(r.get('id'))
    if bad:
        raise SheetNotGraded(f'{len(bad)} of {len(rows)} {what} rows are not graded '
                             f'({", ".join(map(str, bad[:5]))}{"..." if len(bad) > 5 else ""}). '
                             'No precision was computed.')
    return out


def _ratio(correct: int, total: int) -> Optional[float]:
    return correct / total if total else None


def score_sheet(sheet: dict, gate: float = GATE) -> dict:
    """Precision from a filled sheet. Plain precision over the drawn claims is
    the gate figure. The sample over-draws rare classes, so the class-weighted
    figure (each class's precision times its share of all flagged claims) is
    given beside it as the estimate for the vault as a whole."""
    rows = sheet.get('claims', [])
    grades = _graded(rows, _FLAGGED_GRADES, 'flagged')
    correct, total = sum(grades), len(grades)

    def split(field: str, names: Iterable[str]) -> dict:
        out = {}
        for name in names:
            mine = [g for r, g in zip(rows, grades) if r.get(field) == name]
            if mine:
                out[name] = {'correct': sum(mine), 'total': len(mine),
                             'precision': _ratio(sum(mine), len(mine))}
        return out

    by_class = split('class', CLASSES)
    population = (sheet.get('meta') or {}).get('population') or {}
    weight = sum(population.get(k, 0) for k in by_class)
    weighted = (sum(population.get(k, 0) * v['precision'] for k, v in by_class.items()) / weight
                if weight else None)
    precision = _ratio(correct, total)
    result = {
        'correct': correct, 'total': total, 'precision': precision,
        'gate': gate, 'passes': precision is not None and precision >= gate,
        'weighted_precision': weighted,
        'by_class': by_class, 'by_corpus': split('corpus', CORPORA),
        'lexicon': (sheet.get('meta') or {}).get('lexicon'),
        'seed': (sheet.get('meta') or {}).get('seed'),
    }
    unflagged = sheet.get('unflagged', [])
    if unflagged:
        missed = _graded(unflagged, _UNFLAGGED_GRADES, 'unflagged')
        result['unflagged'] = {'missed_volatile': sum(missed), 'total': len(missed)}
    return result


def _pct(value: Optional[float]) -> str:
    return 'n/a' if value is None else f'{value:.3f}'


def render_score(s: dict) -> str:
    out = [f"precision {_pct(s['precision'])} ({s['correct']} of {s['total']} flagged claims correct), "
           f"gate {s['gate']}: {'PASS' if s['passes'] else 'FAIL'}",
           f"class-weighted estimate for the vault: {_pct(s['weighted_precision'])}",
           f"lexicon {s['lexicon']}, seed {s['seed']}", '', 'by class:']
    out += [f"  {k}: {v['correct']} of {v['total']} ({_pct(v['precision'])})"
            for k, v in s['by_class'].items()]
    out += ['by corpus:']
    out += [f"  {k}: {v['correct']} of {v['total']} ({_pct(v['precision'])})"
            for k, v in s['by_corpus'].items()]
    if 'unflagged' in s:
        u = s['unflagged']
        out += ['', f"recall read (not part of the gate): {u['missed_volatile']} of "
                    f"{u['total']} unflagged sentences were volatile claims the classifier missed"]
    return '\n'.join(out)


# ── CLI ─────────────────────────────────────────────────────────────────────

def _inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def _write_out(path: Path, payload: dict, memory_dir: Optional[Path]):
    if memory_dir is not None and _inside(path, memory_dir):
        raise SystemExit(f'refusing to write {path}: it is inside the memory directory. '
                         'This tool is read-only there.')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def _default_memory_dir(project_path: Optional[str]) -> Path:
    """The project's memory directory, resolved the way the sibling probes do:
    the canonical checkout through `_harness.wire`, never a literal path."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import _checkout
    import _harness
    checkout = Path(project_path) if project_path else _checkout.default_checkout()
    m, project = _harness.wire(project_path=str(checkout))
    return m._get_memory_path(project).parent


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or '').split('\n\n')[0])
    ap.add_argument('--memory-dir', default=None,
                    help="memory directory to read (default: this project's own)")
    ap.add_argument('--project-path', default=None,
                    help="canonical project checkout whose memory to read (default: "
                         "this repo's own root); ignored with --memory-dir")
    ap.add_argument('--out', default=None,
                    help='write the report as JSON here (default: '
                         'data/memory-eval/provenance_census.json, gitignored). '
                         'It quotes memory: never commit it')
    ap.add_argument('--no-write', action='store_true', help='print only, write no report')
    ap.add_argument('--index', action='store_true',
                    help='list the volatile lines of the curated MEMORY.md index')
    ap.add_argument('--sample', type=int, metavar='N',
                    help='draw N flagged claims as a grading sheet (needs --seed and --sheet)')
    ap.add_argument('--seed', type=int, help='seed for --sample')
    ap.add_argument('--unflagged', type=int, default=0, metavar='N',
                    help='also draw N unflagged sentences for the recall read')
    ap.add_argument('--class-floor', type=int, default=CLASS_FLOOR,
                    help=f'draw at least this many per class (default {CLASS_FLOOR})')
    ap.add_argument('--sheet', default=None, help='where --sample writes the grading sheet')
    ap.add_argument('--exclude-sheet', action='append', default=[], metavar='PATH',
                    help='leave out every sentence on this earlier sheet (repeatable)')
    ap.add_argument('--not-flagged-by', default=None, metavar='OLD_TOOL',
                    help='with --sample: draw only from claims an earlier copy of this '
                         'file does not flag (what a revised lexicon added)')
    ap.add_argument('--score', default=None, metavar='SHEET',
                    help='report precision from a filled grading sheet')
    ap.add_argument('--gate', type=float, default=GATE,
                    help=f'precision the sheet must reach (default {GATE})')
    args = ap.parse_args(argv)

    if args.score:
        sheet = json.loads(Path(args.score).read_text(encoding='utf-8'))
        print(render_score(score_sheet(sheet, args.gate)))
        return 0

    if args.sample is not None and (args.seed is None or not args.sheet):
        ap.error('--sample needs --seed and --sheet')

    memory_dir = (Path(args.memory_dir) if args.memory_dir
                  else _default_memory_dir(args.project_path))
    repo = Path(__file__).resolve().parent.parent.parent
    keys = config_keys_from_source(repo)
    key_rules = config_rules(keys)
    units = read_vault(memory_dir)
    claims = claims_of(units, key_rules)

    if args.sample is not None:
        baseline = None
        if args.not_flagged_by:
            claims, baseline = newly_flagged(claims, Path(args.not_flagged_by), keys)
        sheet = draw_sheet(claims, args.sample, args.seed, args.unflagged,
                           args.class_floor, excluded_keys(args.exclude_sheet))
        if baseline:
            sheet['meta']['not_flagged_by'] = baseline
        _write_out(Path(args.sheet), sheet, memory_dir)
        meta = sheet['meta']
        print(f"drew {len(sheet['claims'])} flagged and {len(sheet['unflagged'])} unflagged "
              f"sentences, seed {args.seed}, lexicon {meta['lexicon']}")
        print(f"flagged population by class: {meta['population']}")
        print(f"drawn by class: {meta['allocation']}")
        print(f'sheet: {args.sheet}')
        return 0

    listing = index_listing(claims)
    bullets = sum(1 for u in units if u.corpus == 'index')
    if args.index:
        print(render_index_listing(listing, bullets))
    else:
        rows = census(units, claims)
        print(f'lexicon {lexicon_hash()}, {len(key_rules) and len([k for k in keys if "_" in k])} '
              'config keys from source')
        print(render_census(rows))
    if not args.no_write:
        out = Path(args.out) if args.out else repo / 'data' / 'memory-eval' / 'provenance_census.json'
        _write_out(out, {'lexicon': lexicon_hash(), 'census': census(units, claims),
                         'index_bullets': bullets, 'index_listing': listing}, memory_dir)
        print(f'report: {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
