"""The per-line delivery gate for the always-loaded index: the rules (MC-892 U2).

A line of MEMORY.md reaches every prompt. A line moved out of it reaches a
prompt only when retrieval happens to return something that says the same
thing. This module answers one question per line: on the real messages where
the line was needed, was something that carries its knowledge delivered?

IT DECIDES NOTHING AND MOVES NOTHING. Everything here is a pure function:
text and numbers in, a verdict out. No file is read or written, no line is
removed, moved or stamped, and nothing in this unit consumes a verdict. The
weekly script (`tools/memory-eval/index_gate.py`) collects the evidence, calls
these rules and writes a report. Plan and measurements:
`docs/MC892_INDEX_EVICTION_PLAN.md`, sections 3 to 5.

WHY THE RULES ARE THIS STRICT (seat 7's F1, 2026-09-01). 67 index lines were
copied into the archive, a check confirmed the archive had grown by exactly
67 units, and the lines were then delivered on 0 of 160 tasks. Each step that
looked like evidence was not:

  * A copy existing is not delivery. So a carrier counts only when the
    production search returned it for a real message (`judge`, rule 3), and
    the line's own moved copy is never a carrier (`is_moved_copy`).
  * A line retrieving itself is not delivery. So the only queries are real
    user messages, and a message that quotes the line is not one of them
    (`quotes_line`).
  * No evidence is not a pass. Zero need events, missing counters, a failed
    replay or an absent section list all return STAY (`evidence_problems`,
    `judge`).

THE PASS RULE (plan 3.2). A line may leave only when all of these hold:

  1. it has at least one carrier;
  2. it has at least `MIN_NEED_EVENTS` need events under the strict cut-off;
  3. a carrier was delivered on at least `PASS_RATE` of need events under the
     strict cut-off AND under the loose one (on 2026-12-18 the verdict of 12
     of 14 passing lines flipped with that one parameter, hence both);
  4. a carrier has a production delivery in the last `RECENT_DELIVERY_DAYS`
     days, from the live counters and not from the replay;
  5. its section is on the operator's list (`index_evictable_sections`,
     default empty), and is not a section that always stays.

Feedback and gotchas always stay (`ALWAYS_RESIDENT_WORDS`): a standing
instruction must reach every prompt, and a gotcha is needed at a moment in
the tool stream that no user message announces, where nothing delivers.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from mc.memory_index_guard import FOLD_FILE

PASS = 'PASS'
STAY = 'STAY'

# A message "needs" a line when they share this many distinctive tokens.
STRICT_SHARED = 3
LOOSE_SHARED = 2
# Fewer need events than this is no evidence either way.
MIN_NEED_EVENTS = 5
# Share of need events on which a carrier must have been delivered, as a
# fraction (4/5), so the comparison is in whole numbers.
PASS_RATE = (4, 5)
# A token is distinctive when at most this share of corpus units hold it,
# and never fewer than the floor (a share means nothing on a small corpus).
DISTINCTIVE_DF_SHARE = 0.005
DISTINCTIVE_DF_FLOOR = 5
# A unit is a line's twin when it holds this share of the line's distinctive
# tokens (the cut-off the archive dedupe already uses), and the line has at
# least this many of them.
TWIN_SHARE = 0.6
MIN_DISTINCTIVE = 3
# Real messages are taken from this many days back.
WINDOW_DAYS = 90
# Rule 4, and how old the counters must be before their silence means anything.
RECENT_DELIVERY_DAYS = 30
COUNTERS_MIN_AGE_DAYS = 30
# Under this many real messages the replay is not a sample.
MIN_REAL_MESSAGES = 1000
# A verdict older than this allows nothing (read by a later unit, stored here
# so the writer and the reader share one number).
VERDICT_MAX_AGE_DAYS = 7
# A heading containing one of these never has a line leave, whatever the
# operator's list says.
ALWAYS_RESIDENT_WORDS = ('feedback', 'gotcha')

# Reasons a line stays. The first block is about the line, the second about
# the run: with any of those, every line stays.
NO_CARRIER = 'no carrier'
FEW_NEED_EVENTS = 'fewer than 5 need events'
UNDELIVERED_STRICT = 'carrier delivered on under 80% of need events (3 shared tokens)'
UNDELIVERED_LOOSE = 'carrier delivered on under 80% of need events (2 shared tokens)'
NO_RECENT_DELIVERY = 'no production delivery of a carrier in the last 30 days'
SECTION_RESIDENT = 'section always stays (feedback, gotchas)'
SECTION_NOT_LISTED = 'section is not on the evictable list'
NO_SECTION_LIST = 'no evictable section list is configured'
COUNTERS_MISSING = 'delivery counters missing or unreadable'
COUNTERS_YOUNG = 'delivery counters are younger than 30 days'
FEW_MESSAGES = 'fewer than 1,000 real messages found'
REPLAY_FAILED = 'the replay raised'

_MD_LINK_RE = re.compile(r'\[([^\]]*)\]\(([^)\s]+)\)')
_WIKILINK_RE = re.compile(r'\[\[([^\]\n]+)\]\]')
_BULLET_RE = re.compile(r'^[-*+]\s+')
_DATE_RE = re.compile(r'^\[(\d{4}-\d{2}-\d{2})(?: auto)?\]\s*')
_WORD_RE = re.compile(r'[a-z0-9]+')
# A year or a small number says nothing about a subject.
_NOISE_TOKEN_RE = re.compile(r'20\d\d|\d{1,3}')
_NOW_RE = re.compile(r'^\[Now [^\]]*\]\s*')
_PARA_RE = re.compile(r'\n\s*\n')
# A whole injected block: `<system-reminder> ... </system-reminder>`, blank
# lines inside it included.
_TAG_BLOCK_RE = re.compile(r'<([a-z][\w-]*)>.*?</\1>', re.S)


def default_tokens(text):
    """The search tokenizer's rule (`mc.memory._mem_tokens`). The script passes
    the real one; this copy keeps the module usable without it."""
    return [t for t in _WORD_RE.findall((text or '').lower()) if len(t) >= 3]


# ── real messages ───────────────────────────────────────────────────────────

def clean_message(text):
    """A user message with injected text removed: tagged blocks
    (`<system-reminder>...</system-reminder>`, pasted blocks), any other
    paragraph that opens with a tag, a `--- ` section rule, a bullet of
    auto-surfaced memory, the reply-budget hook line, and the `[Now ...]`
    clock prefix. What is left is what the person or the dispatcher wrote."""
    keep = []
    for para in _PARA_RE.split(_TAG_BLOCK_RE.sub('\n\n', text or '')):
        s = _NOW_RE.sub('', para.strip()).strip()
        if not s or s.startswith(('<', '--- ', '\u2022', '[reply budget]')):
            continue
        keep.append(s)
    return '\n\n'.join(keep).strip()


def message_key(text):
    """Identity of a message for removing exact repeats: case and spacing set
    aside, first 400 characters (a dispatched brief sent to five agents is one
    moment of need, not five)."""
    norm = ' '.join((text or '').split())[:400].lower()
    return hashlib.sha1(norm.encode('utf-8')).hexdigest()


# ── index lines ─────────────────────────────────────────────────────────────

@dataclass
class IndexLine:
    number: int                  # 1-based line number in the index
    heading: str                 # the heading it sits under, '' when none
    text: str                    # the line, stripped
    date: str = ''               # `[YYYY-MM-DD]` at its start, if any
    links: list = field(default_factory=list)   # link targets, `.md` removed
    size: int = 0                # bytes it costs the index, newline included


def _body(text):
    """A bullet's text with the bullet and a leading date stamp removed."""
    s = _BULLET_RE.sub('', ' '.join((text or '').split()), count=1)
    return _DATE_RE.sub('', s, count=1)


def line_hash(text):
    """What a verdict is bound to: the line's text, spacing set aside. A
    line that was edited is a different claim and its verdict no longer
    applies."""
    return hashlib.sha256(' '.join((text or '').split()).encode('utf-8')).hexdigest()


def visible_text(text):
    """The words of a line: a markdown link reads as its label, a wikilink as
    its target, so a link's file name is not counted as subject matter twice."""
    s = _MD_LINK_RE.sub(lambda k: k.group(1), text or '')
    return _WIKILINK_RE.sub(lambda k: k.group(1), s)


def parse_lines(index_text):
    """-> [IndexLine] for every bullet of the index. Headings set the section;
    prose, blank lines and anything inside a code fence are not lines."""
    out, heading, in_fence = [], '', False
    text = (index_text or '').replace('\r\n', '\n')
    for i, raw in enumerate(text.split('\n')):
        s = raw.strip()
        if s.startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if s.startswith('#'):
            heading = s.lstrip('#').strip()
            continue
        if not _BULLET_RE.match(s):
            continue
        links = []
        for _label, target in _MD_LINK_RE.findall(s):
            target = target.split('#', 1)[0]
            if target.lower().endswith('.md'):
                links.append(target[:-3])
        links += [t.split('|', 1)[0].strip() for t in _WIKILINK_RE.findall(s)]
        date = _DATE_RE.match(_BULLET_RE.sub('', s, count=1))
        out.append(IndexLine(number=i + 1, heading=heading, text=s,
                             date=date.group(1) if date else '', links=links,
                             size=len(s.encode('utf-8')) + 1))
    return out


# ── distinctive tokens, carriers ────────────────────────────────────────────

def document_frequency(units):
    """{token: number of corpus units holding it}. `units` are the search
    corpus's own dicts; only their `tf` is read."""
    df = Counter()
    for u in units:
        df.update(u['tf'].keys())
    return df


def distinctive_limit(n_units):
    return max(DISTINCTIVE_DF_FLOOR, int(DISTINCTIVE_DF_SHARE * n_units))


def distinctive(tokens, df, n_units):
    """The tokens of `tokens` rare enough to say what a line is about."""
    limit = distinctive_limit(n_units)
    return {t for t in set(tokens)
            if df.get(t, 0) <= limit and not _NOISE_TOKEN_RE.fullmatch(t)}


def is_fold_file(name):
    """True for the file the index guard moves lines into."""
    name = (name or '').split('#', 1)[0]
    return name == FOLD_FILE or name.endswith('_' + FOLD_FILE)


def is_moved_copy(unit, line_text):
    """True when `unit` is the line itself somewhere else: anything in the
    fold file, or a unit whose text is the line's text. A moved copy is never
    a carrier: that a copy exists is what was checked the time the lines were
    then delivered on 0 of 160 tasks."""
    if is_fold_file(unit.get('file')):
        return True
    return _body(unit.get('text')) == _body(line_text) and bool(_body(line_text))


def unit_keys(unit):
    """The names a unit is known by, in a hit and in the counters: its uid,
    and for a whole-file note its file name."""
    keys = set()
    if unit.get('uid'):
        keys.add(unit['uid'])
    if unit.get('cls') in ('topic', 'position') and unit.get('file'):
        keys.add(unit['file'])
    if not keys and unit.get('file'):
        keys.add(unit['file'])
    return keys


def find_carriers(lines, line_tokens, units, *, link_key=None):
    """-> one set of unit keys per line: the units that hold its knowledge.

    (a) a note the line links to, when the link resolves to a live topic or
        position unit;
    (b) a topic, position or archive unit holding at least `TWIN_SHARE` of the
        line's distinctive tokens, when the line has at least
        `MIN_DISTINCTIVE` of them.

    Managed entries (the session log) are not carriers: they rotate out. A
    moved copy of the line is not one either.
    """
    link_key = link_key or (lambda s: re.sub(r'[^a-z0-9]', '', (s or '').lower()))
    by_key = {}
    for u in units:
        if u.get('cls') in ('topic', 'position'):
            by_key.setdefault(link_key(u['file'].rsplit('.', 1)[0]), u)
    wanted = set().union(*line_tokens) if line_tokens else set()
    holders = defaultdict(list)
    for ui, u in enumerate(units):
        if u.get('cls') == 'managed':
            continue
        for t in u['tf']:
            if t in wanted:
                holders[t].append(ui)
    out = []
    for line, dist in zip(lines, line_tokens):
        carriers = set()
        for target in line.links:
            u = by_key.get(link_key(target))
            if u is not None and not is_moved_copy(u, line.text):
                carriers |= unit_keys(u)
        if len(dist) >= MIN_DISTINCTIVE:
            shared = Counter()
            for t in dist:
                shared.update(holders.get(t, ()))
            for ui, k in shared.items():
                if k / len(dist) >= TWIN_SHARE and not is_moved_copy(units[ui], line.text):
                    carriers |= unit_keys(units[ui])
        out.append(carriers)
    return out


# ── need events ─────────────────────────────────────────────────────────────

def quotes_line(message_text, line_text):
    """True when the message contains the line's own words in a row. Such a
    message is the line's text, not a moment the line was needed, and using
    it would let a line vouch for its own copy."""
    body = ' '.join(visible_text(_body(line_text)).lower().split())
    return bool(body) and body in ' '.join((message_text or '').lower().split())


def need_events(lines, line_tokens, messages, message_tokens):
    """-> {line position: [(message position, shared distinctive tokens)]} for
    every pair sharing at least `LOOSE_SHARED`. `messages` are the cleaned
    texts, `message_tokens` their token sets."""
    lines_of = defaultdict(list)
    for li, dist in enumerate(line_tokens):
        for t in dist:
            lines_of[t].append(li)
    need = defaultdict(list)
    for mi, toks in enumerate(message_tokens):
        shared = Counter()
        for t in toks:
            shared.update(lines_of.get(t, ()))
        for li, k in shared.items():
            if k >= LOOSE_SHARED and not quotes_line(messages[mi], lines[li].text):
                need[li].append((mi, k))
    return need


def delivered_keys(hits):
    """The unit keys in one search result."""
    keys = set()
    for h in hits or ():
        keys |= unit_keys(h)
    return keys


def kept_on_a_turn(hits, topk):
    """The part of a live-turn search that is put into the prompt: every
    position hit, and the first `topk` other hits (`mc.memory_turn`). The
    search itself runs deeper so a suppressed hit can be replaced."""
    positions = [h for h in hits or () if h.get('cls') == 'position']
    notes = [h for h in hits or () if h.get('cls') != 'position']
    return positions + notes[:max(1, int(topk))]


# ── the verdict ─────────────────────────────────────────────────────────────

@dataclass
class Evidence:
    """What one run knows that is not about any single line."""
    now: datetime
    n_messages: int = 0
    counters_since: str | None = None     # ISO time the live counters began
    counters_error: str = ''              # why they could not be read, if so
    replay_error: str = ''                # the exception text, if the replay raised
    sections: list | None = None          # evictable headings; None = not configured


@dataclass
class LineFacts:
    heading: str = ''
    carriers: set = field(default_factory=set)
    need_strict: int = 0
    hit_strict: int = 0
    need_loose: int = 0
    hit_loose: int = 0
    last_delivery: str | None = None      # newest production delivery of a carrier


def _parse_time(value):
    try:
        when = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _meets_rate(hit, need):
    return need > 0 and hit * PASS_RATE[1] >= need * PASS_RATE[0]


def _heading_key(heading):
    return ' '.join((heading or '').lstrip('#').lower().split())


def always_resident(heading):
    low = (heading or '').lower()
    return any(w in low for w in ALWAYS_RESIDENT_WORDS)


def evidence_problems(ev):
    """Reasons that make EVERY line stay this run (plan 3.3)."""
    out = []
    since = _parse_time(ev.counters_since) if not ev.counters_error else None
    if since is None:
        out.append(COUNTERS_MISSING)
    elif ev.now - since < timedelta(days=COUNTERS_MIN_AGE_DAYS):
        out.append(COUNTERS_YOUNG)
    if ev.n_messages < MIN_REAL_MESSAGES:
        out.append(FEW_MESSAGES)
    if ev.replay_error:
        out.append(REPLAY_FAILED)
    if not ev.sections:
        out.append(NO_SECTION_LIST)
    return out


def judge(facts, ev):
    """-> (PASS or STAY, [every reason the line stays]). PASS only when the
    list is empty: a line stays on any doubt, and the reasons say which."""
    reasons = list(evidence_problems(ev))
    if not facts.carriers:
        reasons.append(NO_CARRIER)
    if facts.need_strict < MIN_NEED_EVENTS:
        reasons.append(FEW_NEED_EVENTS)
    elif not _meets_rate(facts.hit_strict, facts.need_strict):
        reasons.append(UNDELIVERED_STRICT)
    if facts.need_loose >= MIN_NEED_EVENTS and not _meets_rate(
            facts.hit_loose, facts.need_loose):
        reasons.append(UNDELIVERED_LOOSE)
    last = _parse_time(facts.last_delivery)
    if last is None or ev.now - last > timedelta(days=RECENT_DELIVERY_DAYS):
        reasons.append(NO_RECENT_DELIVERY)
    if always_resident(facts.heading):
        reasons.append(SECTION_RESIDENT)
    elif ev.sections and _heading_key(facts.heading) not in {
            _heading_key(s) for s in ev.sections}:
        reasons.append(SECTION_NOT_LISTED)
    return (STAY if reasons else PASS), reasons


def loose_class(facts):
    """The four classes of the plan's hand run (section 5), which used the
    loose cut-off alone. For comparing a run with that table; not a verdict."""
    if not facts.carriers:
        return 'no carrier'
    if facts.need_loose < MIN_NEED_EVENTS:
        return 'fewer than 5 need events'
    if _meets_rate(facts.hit_loose, facts.need_loose):
        return 'pass'
    return 'delivered on under 80%'


def passes_cutoff(facts, strict):
    """Rules 1 to 3 under ONE cut-off, for the same comparison."""
    need, hit = ((facts.need_strict, facts.hit_strict) if strict
                 else (facts.need_loose, facts.hit_loose))
    return bool(facts.carriers) and need >= MIN_NEED_EVENTS and _meets_rate(hit, need)
