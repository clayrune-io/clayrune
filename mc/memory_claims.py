"""Memory claim classifier (MC-916 U1): which sentences of a memory unit
assert a present state of the system.

`docs/MEMORY_PROVENANCE_SPEC.md` section 4. A memory statement such as
"abc1234 is local only", "scribe_enabled=true" or "the server needs a
restart" can stop being true without anyone editing the note. This module
splits a unit into sentences and files each one as DURABLE (no class) or
VOLATILE with one of six classes, so a later unit can label it.

    rules = config_rules(<the server's config keys>)
    for claim in claims(unit_text, rules):
        claim.sentence, claim.volatile, claim.cls

PURE. No I/O, no model call, no import of server state. The config-key
registry is passed in by the caller (spec 4.4), so the lexicon tracks the
code's own registry without this module importing it.

Every rule is one named line: a class, a name, a pattern, and (some) an
anchor the sentence must also contain. Every reason a match is NOT counted
is a named guard in `_guard`. `trace()` shows both for one sentence, which is
where to start when a sentence is filed wrongly.

Patterns are case-SENSITIVE unless wrapped in (?i:...): a case-insensitive
`ON\\b` matched the word "on" and flagged 67% of the archive in the first
census (spec 1.3). Lower-case on/off is a value only directly after a state
predicate and before the end of its clause (_ONOFF_LC).

`tools/memory-eval/provenance_census.py` measures this module's precision on
a hand-graded sample and stamps every grading sheet with a hash of this
file. Change a rule here and any earlier precision figure stops applying.
"""
import re
from typing import Iterable, List, NamedTuple, Optional, Pattern, Sequence, Tuple

CLASSES = ('config', 'vcs', 'runtime', 'install', 'account', 'deploy')


class Rule(NamedTuple):
    cls: str
    name: str
    pattern: Pattern[str]
    anchor: Optional[Pattern[str]]


class Hit(NamedTuple):
    cls: str
    rule: str
    start: int
    end: int


# ── building blocks ─────────────────────────────────────────────────────────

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

_VERSION_ANCHOR = re.compile(
    r'(?i:\b(?:cli|version|release|package|plugin|sdk|apk|build|installer'
    r'|codex|claude|gemini|qwen|node|python|npm|playwright|chromium)\b)')

# "live" as a predicate: the clause ends there or a function word follows.
# "not live bug" and "a LIVE session" name a thing and assert nothing.
_LIVE_TAIL = (r'(?=\s*(?:$|[,.;:)(\]]|[-\u2013\u2014](?:\s|$)|(?i:on|in|at|for|and|but|or|since|behind'
              r'|now|yet|to|with|as|again|today|everywhere|globally|locally|remotely|publicly'
              r'|there|here|after|before|until|via|from|by|too|only)\b))')

# A date straight after the word makes it an event ("shipped & live
# 2026-06-03"), which is history and stays durable (spec 4.2).
_NOT_DATED = r'(?!\s*(?:\(|(?i:on|as of)\s+)?\d{4}-\d\d-\d\d)'

# A tag closes its clause: "note-taker (live).", never "disk (live) + archive".
_CLAUSE_END = r'(?=\s*(?:$|[.;,]|[-\u2013\u2014](?:\s|$)))'

# What "X is the default ..." has to name for it to be a setting. "X is the
# default reviewer" is a working convention between agents, not a config state.
_DEFAULT_NOUN = (r'(?i:runtime|mode|model|provider|engine|effort|tier|profile|port|theme|shell'
                 r'|setting|value|behaviou?r)')


def _rx(pattern: str) -> Pattern[str]:
    return re.compile(pattern)


# ── the rules ───────────────────────────────────────────────────────────────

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
        r'\b(?i:is|are|stays|remains)\s+(?i:now\s+|still\s+|currently\s+|already\s+)?the\s+default'
        r'(?:\s+' + _DEFAULT_NOUN + r'\b|' + _CLAUSE_END + r')'), None),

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
        r'(?<!_)\((?i:live|now live|live now|not live)(?:[,;][^)]{0,24})?\)(?!_)' + _CLAUSE_END), None),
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


# ── the guards: why a match is not an assertion of present state ────────────

# cause: a `_why:_` clause gives the cause of what the entry reports, and the
# lesson drawn from it. Spec 4.3 files causes as durable. It often words a
# mechanism in the present tense ("a cold start leaves the vault locked"),
# which is how the system behaves, not the state it is in.
CAUSE_MARK = '_why:_'

# hedge: a condition, a modal, a purpose or a generic just before the match
# ("any branch that is not pushed"). Spec 4.2 wants a present-tense or
# unqualified predicate.
_HEDGE = re.compile(
    r"(?i:\b(?:if|when|whenever|unless|until|once|whether|while|in case|so that"
    r"|would|should|must|could|might|may|will|shall|won't|to be|ensure[sd]?"
    r"|make sure|verif(?:y|ies)|assum\w+|expect\w*|want\w*|where|whose|any|every"
    r"|each)\b)")
_HEDGE_WINDOW = 60

# condition: a condition word governs its whole clause, however long:
# "Begins when <70 characters of subject> are merged". No comma, colon,
# semicolon or dash may sit between the word and the match.
_CONDITION = re.compile(
    r'(?i:\b(?:if|when|whenever|unless|until|once|whether|in case|as soon as|so that)\b)')
_CLAUSE_BREAK = re.compile(r'[,;:]|\s[-\u2013\u2014]\s')

# past: a state told as history is not a present state. The marker can come
# before the predicate ("was running old code") ...
_PAST = re.compile(r'(?i:\b(?:was|were|had|been|used to|previously|formerly|at the time)\b)')
_PAST_WINDOW = 30
# ... or straight after it: "unpushed at the time", "vault locked earlier".
_PAST_AFTER = re.compile(
    r'(?i:\s*,?\s*(?:at the time|back then|at that point|when (?:this was )?written'
    r'|earlier|previously|until then)\b)')

# wanted: a state someone asks for is not the state: "need default-on".
# Directly before the match only: "needs the vault unlocked" does say the
# vault is locked.
_WANTED = re.compile(r'(?i:\b(?:needs?|needed|wants?|wanted)\s+$)')

# example: "(e.g. Codex allowance exhausted)" illustrates a rule. Nothing may
# close the example between the marker and the match.
_EXAMPLE = re.compile(r'(?i:\b(?:e\.g\.|for example|for instance|such as)(?=[\s,:]))')
_EXAMPLE_END = re.compile(r'[);]|[.!?]\s')
_ABBREVIATION = re.compile(r'(?i:\b(?:e\.g|i\.e|vs|cf)\.$)')

# quoted: somebody's words, not this note's claim. Double quotes pair by
# count. A single quote opens only after a non-word character and closes only
# before one, so the apostrophes of "isn't" and "sessions'" open nothing.
_DOUBLE_QUOTES = '"\u201c\u201d'
_SINGLE_QUOTED = re.compile(
    r"(?<![\w'])'(?=[^\s'])(?:[^']|'(?=\w))*?(?<=\S)'(?!\w)"
    r'|\u2018[^\u2019]*\u2019')


def _guard(sentence: str, start: int, end: int) -> Optional[str]:
    """The name of the guard that stops the match at [start, end) from being
    an assertion of present state, or None when it is one."""
    if sentence.startswith(CAUSE_MARK):
        return 'cause'
    # A tag joined on after a full stop ("... every reply. OFF") opens its own
    # clause: nothing in the sentence before it qualifies it. The stop of
    # "e.g." is not a full stop.
    before = sentence[:start].rstrip()
    own_clause = sentence[start] in '.!?' or (
        before[-1:] in ('.', '!', '?') and not _ABBREVIATION.search(before))
    if not own_clause:
        if _HEDGE.search(sentence, max(0, start - _HEDGE_WINDOW), start):
            return 'hedge'
        breaks = [m.end() for m in _CLAUSE_BREAK.finditer(sentence, 0, start)]
        if _CONDITION.search(sentence, breaks[-1] if breaks else 0, start):
            return 'condition'
        if _PAST.search(sentence, max(0, start - _PAST_WINDOW), start):
            return 'past'
        if _WANTED.search(sentence[:start]):
            return 'wanted'
        for m in _EXAMPLE.finditer(sentence, 0, start):
            if not _EXAMPLE_END.search(sentence, m.end(), start):
                return 'example'
    if _PAST_AFTER.match(sentence, end):
        return 'past'
    if sum(sentence.count(q, 0, start) for q in _DOUBLE_QUOTES) % 2 == 1:
        return 'quoted'
    if any(m.start() < start < m.end() for m in _SINGLE_QUOTED.finditer(sentence)):
        return 'quoted'
    return None


# ── classifying one sentence ────────────────────────────────────────────────

def trace(sentence: str, key_rules: Sequence[Rule] = ()) -> List[Tuple[Hit, Optional[str]]]:
    """Every rule that matches the sentence, in rule order, with the guard
    that discounts it (None when the match stands). One entry per rule: its
    first standing match, or its first discounted one when none stands. The
    place to look when a sentence is filed wrongly."""
    text = sentence.strip()
    if not text:
        return []
    question = text.endswith('?')
    out: List[Tuple[Hit, Optional[str]]] = []
    rules: Sequence[Rule] = (list(key_rules) if '_' in text else []) + list(_RULES)
    for rule in rules:
        if rule.anchor is not None and not rule.anchor.search(text):
            continue
        first: Optional[Tuple[Hit, Optional[str]]] = None
        for m in rule.pattern.finditer(text):
            hit = Hit(rule.cls, rule.name, m.start(), m.end())
            guard = 'question' if question else _guard(text, m.start(), m.end())
            if guard is None:
                first = (hit, None)
                break
            if first is None:
                first = (hit, guard)
        if first is not None:
            out.append(first)
    return out


def classify(sentence: str, key_rules: Sequence[Rule] = ()) -> List[Hit]:
    """Every volatile-claim hit in one sentence, in rule order; [] when the
    sentence is durable. Pure. `key_rules` is `config_rules(<registry keys>)`."""
    return [hit for hit, guard in trace(sentence, key_rules) if guard is None]


def primary_class(hits: Sequence[Hit]) -> Optional[str]:
    """The one class a sentence is filed under: the first in CLASSES order."""
    found = {h.cls for h in hits}
    for cls in CLASSES:
        if cls in found:
            return cls
    return None


# ── splitting a unit into sentences ─────────────────────────────────────────

MIN_SENTENCE_CHARS = 15

_FENCE = re.compile(r'```.*?```', re.S)
_COMMENT = re.compile(r'<!--.*?-->', re.S)
# "e.g. Codex" and "i.e. The" do not end a sentence.
_SENT_SPLIT = re.compile(
    r'(?<=[.!?])(?<![eE]\.g\.)(?<![iI]\.e\.)(?<!\bvs\.)(?<!\bcf\.)\s+(?=[A-Z0-9`\[("\'*_>-])'
    r'|;\s+|\s+\|\|\s+')
_LEAD = re.compile(r'^(?:[-*+>]\s+|#{1,6}\s+|\d+\.\s+)+')
_TABLE_RULE = re.compile(r'^\|?[\s:|-]+\|?$')
_MINT_HEADER = re.compile(r'^\*\*(?:Trigger|Date|Artifact):\*\*')

# A state written as a bare tag after its sentence ("... summaries. OFF;").
# It is joined back on, or it is too short to be read at all.
STATE_TAG = re.compile(r'^(?:ON|OFF|LIVE)[.;,]?$')

# A hard-wrapped paragraph: a full-width line that stops mid-clause, and a
# next line that carries on in lower case. "one row per LIVE" / "worker" is
# one clause. Shorter lines are list rows and labels, which stay apart.
_WRAP_MIN = 40
_WRAP_STOP = '.!?:;|'


def _unwrap(text: str) -> List[str]:
    """The lines of `text`, with a hard-wrapped line joined to the one it
    continues."""
    lines: List[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        prev = lines[-1] if lines else ''
        if (len(prev) >= _WRAP_MIN and prev[-1] not in _WRAP_STOP
                and line[:1].islower() and not line.startswith(CAUSE_MARK)):
            lines[-1] = prev + ' ' + line
        else:
            lines.append(line)
    return lines


def split_sentences(text: str) -> List[str]:
    """Sentences of a unit, in order, deduped. Fenced code is not prose. A
    `_why:_` clause runs to the end of its line and stays one sentence, with
    its marker, so the classifier can see it is a cause."""
    text = _COMMENT.sub(' ', _FENCE.sub(' ', text))
    pieces: List[str] = []
    for line in _unwrap(text):
        head, mark, cause = line.partition(CAUSE_MARK)
        pieces += _SENT_SPLIT.split(head)
        if mark:
            pieces.append(f'{CAUSE_MARK} {cause.strip()}')
    out: List[str] = []
    seen = set()
    kept = False               # was the piece just before this one kept
    for piece in pieces:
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


# ── a unit ──────────────────────────────────────────────────────────────────

class Claim(NamedTuple):
    sentence: str
    cls: Optional[str]          # the volatile class; None when durable
    hits: Tuple[Hit, ...]

    @property
    def volatile(self) -> bool:
        return self.cls is not None


def claims(text: str, key_rules: Sequence[Rule] = ()) -> List[Claim]:
    """Every sentence of a memory unit, each filed as durable (`cls` None) or
    volatile with its class. Pure. A unit with no volatile claim gets no label."""
    out: List[Claim] = []
    for sentence in split_sentences(text):
        hits = tuple(classify(sentence, key_rules))
        out.append(Claim(sentence, primary_class(hits), hits))
    return out
