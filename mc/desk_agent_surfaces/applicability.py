"""Does a surface apply to this product (MC-1151 P3, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 3. Three answers, and a
missing prerequisite is never the same one as "not applicable":

  applicable         the surface takes this kind and every requirement is met
  needs_information  it takes this kind, but something is missing or unconfirmed
  not_applicable     it does not take this kind at all

Only the exact value `True` confirms a requirement. No answer, or anything
else, leaves it unconfirmed, so silence never makes a surface apply.

Pure, stdlib only, no I/O. A repository address is read, never fetched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from mc.desk_agent_surfaces.base import Requirement, Surface

Answers = Mapping[str, bool]
MISSING = 'missing'
UNCONFIRMED = 'unconfirmed'

_GITHUB = re.compile(r'https://(?:www\.)?github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/'
                     r'([A-Za-z0-9._-]+?)(?:\.git)?(?:[/?#].*)?')
_REGISTRY_NAME = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/[A-Za-z0-9._-]+')
_SKILL_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')

_UNIDENTIFIED = 'Add what this product ships before this surface can be judged.'
_APPLIES = 'Everything this surface needs is confirmed.'


@dataclass(frozen=True)
class Blocker:
    key: str
    state: str      # MISSING or UNCONFIRMED
    label: str
    detail: str


@dataclass(frozen=True)
class Assessment:
    surface_id: str
    artifact_id: str | None
    status: str     # desk_agent_schema.APPLICABILITY
    reason: str
    blockers: tuple[Blocker, ...] = ()


def github_slug(artifact: Mapping) -> str:
    """'owner/repo' when the artifact's public URL is a GitHub repository."""
    m = _GITHUB.fullmatch(artifact.get('public_url') or '')
    return f'{m.group(1)}/{m.group(2)}' if m else ''


def _derived(check: str, artifact: Mapping) -> bool:
    if check == 'github_repo':
        return bool(github_slug(artifact))
    pattern = _REGISTRY_NAME if check == 'registry_name' else _SKILL_NAME
    return bool(pattern.fullmatch(artifact.get('identity') or ''))


def _blocker(req: Requirement, artifact: Mapping | None, answers: Answers) -> Blocker | None:
    if req.check:
        if artifact is not None and _derived(req.check, artifact):
            return None
        state = MISSING
    else:
        answer = answers.get(req.key)
        if answer is True:
            return None
        state = MISSING if answer is False else UNCONFIRMED
    return Blocker(req.key, state, req.label, req.detail)


def _reason(blockers: list[Blocker]) -> str:
    parts = []
    for state, lead in ((MISSING, 'Missing'), (UNCONFIRMED, 'Not confirmed yet')):
        labels = [b.label for b in blockers if b.state == state]
        if labels:
            parts.append(f'{lead}: {", ".join(labels)}.')
    return ' '.join(parts)


def assess(surface: Surface, artifact: Mapping | None, answers: Answers) -> Assessment:
    """One surface against one artifact (or the product, for a docs surface)."""
    aid = None if surface.product_level or artifact is None else artifact['id']
    kind = None
    if not surface.product_level:
        if artifact is None:
            return Assessment(surface.surface_id, None, 'needs_information', _UNIDENTIFIED)
        kind = artifact['kind']
        if kind not in surface.kinds:
            note = dict(surface.kind_notes).get(kind, surface.not_applicable)
            return Assessment(surface.surface_id, aid, 'not_applicable', note)
    blockers = [b for b in (_blocker(r, artifact, answers) for r in surface.requirements
                            if not r.kinds or kind in r.kinds) if b]
    if blockers:
        return Assessment(surface.surface_id, aid, 'needs_information', _reason(blockers),
                          tuple(blockers))
    return Assessment(surface.surface_id, aid, 'applicable', _APPLIES)


def assess_product(surfaces: Mapping[str, Surface], artifacts: list | None,
                   answers: Mapping[str, Answers]) -> dict[str, list[Assessment]]:
    """Every surface for one product.

    `artifacts` is None while the owner has not said what ships, and [] for a
    product that ships nothing installable. `answers` is keyed by artifact id,
    with '' for the product-level questions of the documentation cards.
    """
    out: dict[str, list[Assessment]] = {}
    for sid, surface in surfaces.items():
        if surface.product_level:
            out[sid] = [assess(surface, None, answers.get('', {}))]
        elif artifacts is None:
            out[sid] = [assess(surface, None, {})]
        else:
            matching = [a for a in artifacts if a['kind'] in surface.kinds]
            if matching:
                out[sid] = [assess(surface, a, answers.get(a['id'], {})) for a in matching]
            else:
                notes = dict(surface.kind_notes)
                why = next((notes[a['kind']] for a in artifacts if a['kind'] in notes),
                           surface.not_applicable)
                out[sid] = [Assessment(sid, None, 'not_applicable', why)]
    return out


def prefill(surface: Surface, artifact: Mapping | None,
            supplied: Mapping[str, str] | None = None) -> dict[str, str]:
    """Field values for a new draft: recorded artifact facts, then what the
    owner typed. Anything neither gives stays empty; nothing is made up."""
    values = {f.name: '' for f in surface.template.fields}
    if artifact is not None:
        for field, source in surface.prefill:
            value = (github_slug(artifact) if source == 'github_slug'
                     else artifact.get(source))
            values[field] = value or ''
    for field, value in (supplied or {}).items():
        if field in values:
            values[field] = value
    return values
