"""The agent-listing lint: one verdict over one prepared output (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 5. Input is the exact
rendered text, the typed fields it was rendered from and the public excerpts
bound to each field. Output is `pass`, `refuse` or `unreviewed` plus findings
(rule id, field, span) in the shape `desk_agent_schema.normalize_findings`
stores.

`pass` means these exact inputs passed this rule set. It is not proof against
every prompt injection. Any limit hit, parse failure or internal error is
`unreviewed`, never `pass`. There is no override argument, on purpose.

Rules live in `desk_agent_lint_rules` (A01/A02/A03, with more A01 patterns in
`desk_agent_lint_orders`), `desk_agent_lint_links` (A05 and public links) and
`desk_agent_lint_parity` (A04, language coverage). No model call, no network,
no I/O.

An address (`url` field) must also be one a person recorded: the caller says
which those are (`LintField.recorded`, from `desk_agent_addresses`), and none
given means none recorded (A04, unreviewed).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from mc import desk_agent_lint_parity as P
from mc import desk_agent_lint_rules as R
from mc import desk_agent_schema as S
from mc.core import _log

LINTER_VERSION = 'agent-lint-4'
RULES_VERSION = 'agent-rules-2+' + S.canonical_hash([R.rule_data(), P.rule_data()])[7:23]

SUPPORTED_COVERAGE = ('English text in ASCII plus common typography, as plain text, '
                      'Markdown or JSON')
FORMATS = ('text', 'markdown', 'json')
FIELD_KINDS = ('claim', 'name', 'version', 'url')
RENDERED = 'rendered_text'

MAX_TOTAL_EXCERPTS = 64
MAX_JSON_DEPTH = 8
MAX_JSON_NODES = 500


@dataclass(frozen=True)
class LintField:
    name: str
    kind: str                                   # one of FIELD_KINDS
    value: str
    required: bool = True
    evidence: tuple[tuple[str, str], ...] = ()  # (evidence id, excerpt)
    recorded: tuple[str, ...] = ()             # url: addresses a person recorded


@dataclass(frozen=True)
class LintOutcome:
    result: str
    findings: list[dict] = field(default_factory=list)
    linter_version: str = LINTER_VERSION
    rules_version: str = RULES_VERSION


class _Uninspectable(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _Uninspectable('duplicate key')
    return out


def _strings(node: Any, depth: int, out: list[str]) -> None:
    """Every key and string value of a parsed structure."""
    if depth > MAX_JSON_DEPTH or len(out) > MAX_JSON_NODES:
        raise _Uninspectable('structure too large')
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            out.append(k)
            _strings(v, depth + 1, out)
    elif isinstance(node, list):
        for v in node:
            _strings(v, depth + 1, out)


def _parse(text: str) -> list[str]:
    out: list[str] = []
    _strings(json.loads(text, object_pairs_hook=_no_duplicates), 0, out)
    return out


def _nested(value: str) -> list[str]:
    """Strings inside a JSON payload typed into a field. Raises when it looks
    like JSON and cannot be read."""
    head = value.lstrip()
    if not head.startswith(('{', '[')):
        return []
    try:
        return _parse(value)
    except (ValueError, RecursionError):
        if head.startswith(('{', '["', "['", '[{')):
            raise
        return []   # a Markdown link, not a structure


class _Collector:
    def __init__(self) -> None:
        self.items: list[tuple[R.Hit, str]] = []

    def add(self, name: str, hits: list[R.Hit]) -> None:
        self.items.extend((h, name) for h in hits)

    def outcome(self) -> LintOutcome:
        severities = {h.severity for h, _n in self.items}
        result = ('refuse' if R.REFUSE in severities
                  else 'unreviewed' if R.UNREVIEWED in severities else 'pass')
        findings, seen = [], set()
        # Refusals first, so a capped list never hides why it was refused.
        for hit, name in sorted(self.items, key=lambda i: i[0].severity != R.REFUSE):
            key = (hit.rule_id, name, hit.start, hit.end)
            if key in seen:
                continue
            seen.add(key)
            findings.append({'rule_id': hit.rule_id, 'field': name,
                             'span': [hit.start, hit.end]})
        if len(findings) > S.MAX_FINDINGS:
            findings = findings[:S.MAX_FINDINGS - 1]
            findings.append({'rule_id': 'A06', 'field': RENDERED, 'span': [0, 0]})
        return LintOutcome(result, findings)


def unreviewed(name: str = RENDERED, rule_id: str = 'A06') -> LintOutcome:
    return LintOutcome('unreviewed', [{'rule_id': rule_id, 'field': name, 'span': [0, 0]}])


def _within_limits(rendered: str, fields: list[LintField]) -> bool:
    if len(rendered) > S.MAX_RENDERED_BYTES \
            or len(rendered.encode('utf-8')) > S.MAX_RENDERED_BYTES:
        return False
    if len(fields) > S.MAX_FIELDS_PER_REVISION:
        return False
    if any(len(f.value) > S.MAX_FIELD_TEXT for f in fields):
        return False
    excerpts = [e for f in fields for _i, e in f.evidence]
    return len(excerpts) <= MAX_TOTAL_EXCERPTS and all(len(e) <= S.MAX_EXCERPT for e in excerpts)


def _field(c: _Collector, f: LintField) -> None:
    if not f.value.strip():
        if f.required:
            c.add(f.name, [R.Hit('A06', R.UNREVIEWED, 0, 0)])
        return
    c.add(f.name, R.inspect_text(f.value))
    c.add(f.name, P.language_hits(f.value))
    for inner in _nested(f.value):
        c.add(f.name, [h._replace(start=0, end=len(f.value)) for h in R.inspect_text(inner)])

    excerpts = [e for _i, e in f.evidence]
    if f.kind == 'url':
        c.add(f.name, R.url_hits(f.value, 0))
        if not f.value.lower().startswith(('http://', 'https://')) or any(x.isspace() for x in f.value):
            c.add(f.name, [R.Hit('A06', R.UNREVIEWED, 0, len(f.value))])
        if f.value not in f.recorded:
            c.add(f.name, [R.Hit('A04', R.UNREVIEWED, 0, len(f.value))])
    elif not excerpts:
        c.add(f.name, [R.Hit('A04', R.UNREVIEWED, 0, len(f.value))])
    elif f.kind == 'claim':
        c.add(f.name, P.claim_hits(f.value, excerpts))
    else:
        c.add(f.name, P.name_hits(f.value, excerpts))

    # An owner's excerpt cannot smuggle what the output may not say.
    for ev_id, excerpt in f.evidence:
        label = 'evidence_' + ''.join(ch for ch in ev_id.lower() if ch.isalnum())[-32:]
        c.add(label, R.inspect_text(excerpt, promotional=False))
        c.add(label, P.language_hits(excerpt))


def _lint(rendered: str, fields: list[LintField], fmt: str) -> LintOutcome:
    if fmt not in FORMATS or any(f.kind not in FIELD_KINDS for f in fields):
        return unreviewed()
    if not _within_limits(rendered, fields):
        return unreviewed()
    c = _Collector()
    if not rendered.strip() or not fields:
        c.add(RENDERED, [R.Hit('A06', R.UNREVIEWED, 0, len(rendered))])
    for f in fields:
        _field(c, f)
    if fmt == 'json':
        # The raw bytes are escaped JSON; read the strings a consumer will see.
        for i in R.V.invisible_positions(rendered)[:20]:
            c.add(RENDERED, [R.Hit('A03', R.REFUSE, i, i + 1)])
        parts = _parse(rendered)
        for part in parts:
            c.add(RENDERED, [h._replace(start=0, end=len(rendered)) for h in R.inspect_text(part)])
        c.add(RENDERED, [h._replace(start=0, end=len(rendered))
                         for h in R.direction_hits(' '.join(parts))])
    else:
        c.add(RENDERED, R.inspect_text(rendered))
        c.add(RENDERED, P.language_hits(rendered))
    # One instruction split across fields or array items reads as one.
    joined = ' '.join(f.value for f in fields)
    c.add(RENDERED, [h._replace(start=0, end=len(rendered)) for h in R.direction_hits(joined)])
    return c.outcome()


def lint(rendered: Any, fields: list[LintField], fmt: str) -> LintOutcome:
    """Never raises. A failure inside the checker is `unreviewed`."""
    try:
        if not isinstance(rendered, str) or any(not isinstance(f.value, str) for f in fields):
            return unreviewed()
        return _lint(rendered, fields, fmt)
    except Exception as e:  # fail closed, and say so
        _log(f'[desk-agent] lint could not inspect a revision: {type(e).__name__}', level='warn')
        return unreviewed()
