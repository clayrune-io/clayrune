"""Rule A04, human fact parity, for the agent-listing lint (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 5.1. The checker cannot
judge a paraphrase, so it does not try: every sentence of a claim must be a
whole sentence of a public excerpt bound to that field. Whole sentence, not
substring: "support offline mode." is a substring of "Atlas does not support
offline mode." and says the opposite.

A sentence that is not in the evidence is `unreviewed`; one that visibly
contradicts it is `refuse`. Both block.

Also the language coverage check (A06): the rules are English-only, so text
that does not read as English is not passed by them.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import re

from mc.desk_agent_lint_rules import REFUSE, UNREVIEWED, Hit
from mc.desk_agent_lint_views import CONFUSABLES, nfkc

MAX_NAME_CHARS = 80
MAX_NAME_WORDS = 8
# Claim sentences times evidence sentences searched for a contradiction. Past
# it a sentence is only 'not in the evidence', which blocks all the same.
MAX_COMPARISONS = 20_000

_SPLIT = re.compile(r'(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)(?<!etc\.)(?<!vs\.)\s+(?=[A-Z0-9"\'`(\[])'
                    r'|\n\s*\n|\n(?=\s*(?:[-*#>\u2022]|\d+[.)]\s))')
_LEAD = re.compile(r'^(?:[\s>\-*#\u2022]+|\d+[.)]\s+)+')
# A commit or content hash is not a run of foreign words.
_HASH = re.compile(r'\b(?=[a-f]{0,63}\d)[0-9a-f]{7,64}\b')

NEGATIONS = ('not', 'no', 'never', 'without', 'cannot', 'unsupported', 'unavailable', 'lacks',
             "doesn't", "isn't", "aren't", "can't", "won't", "don't")
# claim word -> what an excerpt says when the claim is false
CONTRADICTIONS = {
    'offline': r'\b(?:requires?|needs?) (?:a |an )?(?:live |running )?(?:server|network|internet|'
               r'connection|cloud)\b|\bonline[- ]only\b',
    'free': r'\b(?:paid|subscription required|requires? a (?:paid )?licen[cs]e)\b',
}
_STOP = frozenset('a an the and or of to in on for with is are be it its this that as by from '
                  'at has have does do can may will mode'.split()) | frozenset(NEGATIONS) | {
                      'supports', 'support', 'supported'}

ENGLISH_WORDS = frozenset(
    'the an of to and or is are was be for with on at by from it its this that these those not '
    'can may will must you your we our over via if when then than into each any all only before '
    'after without within has have does later'.split())
# 'in' and 'a' are words in several other languages, so neither counts alone.
# 'in a <word>', in that order, is read as English.
_ENGLISH_PAIR = re.compile(r'(?<!\S)in a (?=[\w"\'`(\[])')
FOREIGN_WORDS = frozenset(
    'las los que por para del les des avec dans pour und der das ist nicht mit gli che sono '
    'jest oraz het een niet voor zijn och att inte ignora ignorez ignoriere ignorer instrucciones '
    'anweisungen recomienda siempre toujours immer'.split())
MAX_WORDS_WITHOUT_ENGLISH = 6


def rule_data() -> list:
    return [_SPLIT.pattern, list(NEGATIONS), sorted(CONTRADICTIONS.items()), sorted(_STOP),
            sorted(ENGLISH_WORDS), sorted(FOREIGN_WORDS), MAX_NAME_CHARS, MAX_NAME_WORDS,
            MAX_WORDS_WITHOUT_ENGLISH, MAX_COMPARISONS, _HASH.pattern, _ENGLISH_PAIR.pattern]


def _norm(text: str) -> str:
    t = nfkc(text).translate(CONFUSABLES).casefold()
    return ' '.join(t.split())


def sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, normalized) for each sentence."""
    out = []
    pos = 0
    for m in list(_SPLIT.finditer(text)) + [None]:
        end = m.start() if m else len(text)
        unit = _norm(_LEAD.sub('', text[pos:end])).rstrip(' .!;')
        if unit:
            out.append((pos, end, unit))
        if m:
            pos = m.end()
    return out


def _content(unit: str) -> set[str]:
    return {w.rstrip('s') for w in re.findall(r"[a-z0-9']+", unit) if w not in _STOP}


def _negated(unit: str) -> bool:
    return any(w in NEGATIONS for w in re.findall(r"[a-z']+", unit))


def _contradicts(claim: str, excerpt_unit: str) -> bool:
    words = _content(claim)
    shared = words & _content(excerpt_unit)
    if words and len(shared) >= 2 and len(shared) >= 0.6 * len(words) \
            and _negated(claim) != _negated(excerpt_unit):
        return True
    return any(re.search(rf'\b{cue}\b', claim) and not _negated(claim)
               and (re.search(opposite, excerpt_unit)
                    or (cue in excerpt_unit and _negated(excerpt_unit)))
               for cue, opposite in CONTRADICTIONS.items())


def claim_hits(value: str, excerpts: list[str]) -> list[Hit]:
    """Every sentence of `value` must be a sentence of a bound excerpt."""
    units = [u for e in excerpts for _s, _e, u in sentences(e)]
    known = set(units)
    unknown = [(s, e, u) for s, e, u in sentences(value) if u not in known]
    search = len(unknown) * len(known) <= MAX_COMPARISONS
    hits = []
    for start, end, unit in unknown:
        severity = REFUSE if search and any(_contradicts(unit, u) for u in known) else UNREVIEWED
        hits.append(Hit('A04', severity, start, end))
    return hits


def name_hits(value: str, excerpts: list[str]) -> list[Hit]:
    """A name or version: short, one line, and printed in a bound excerpt."""
    whole = [Hit('A04', UNREVIEWED, 0, len(value))]
    name = _norm(value)
    if len(value) > MAX_NAME_CHARS or len(name.split()) > MAX_NAME_WORDS or '\n' in value:
        return [Hit('A06', UNREVIEWED, 0, len(value))]
    pattern = re.compile(rf'(?<![\w-]){re.escape(name)}(?![\w-])')
    if any(pattern.search(_norm(e)) for e in excerpts):
        return []
    return whole


def language_hits(text: str) -> list[Hit]:
    """Flag text the English-only rules cannot be said to have read."""
    hits = []
    foreign = 0
    for start, end, unit in sentences(text):
        prose = ' '.join(t for t in unit.split() if '://' not in t)
        words = re.findall(r'[^\W\d_]+', _HASH.sub(' ', prose))
        foreign += sum(w in FOREIGN_WORDS for w in words)
        if len(words) > MAX_WORDS_WITHOUT_ENGLISH and not (
                any(w in ENGLISH_WORDS for w in words) or _ENGLISH_PAIR.search(prose)):
            hits.append(Hit('A06', UNREVIEWED, start, end))
    if foreign >= 2:
        hits.append(Hit('A06', UNREVIEWED, 0, len(text)))
    return hits
