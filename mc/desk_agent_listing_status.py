"""Whether each listing surface applies, from what a checklist stores (MC-1151 P4a).

The one place that turns stored artifact facts and requirement answers into a
status. It only ever asks `assess`; no status arrives from a caller.

ANSWERS ARE KEPT PER SURFACE AND ARTIFACT. `assess_product` keys them by
artifact alone, and two surfaces can use one key for different things
(`readme` is "at least 40 words" for the Claude directory and "explains the
skill" for skills.sh), so a yes to one must not confirm the other.

Pure: reads the document it is given.
"""
from __future__ import annotations

from typing import Any

from mc import desk_agent_removed as removed
from mc.desk_agent_surfaces import registry as R
from mc.desk_agent_surfaces.applicability import Assessment, assess, assess_product

CONFIRMED, MISSING, NOT_ANSWERED = 'confirmed', 'missing', 'not_answered'


def declared_artifacts(checklist: dict) -> list | None:
    """None until the owner has said what ships; [] means nothing installable."""
    arts = checklist.get('artifacts') or []
    return arts if checklist.get('artifacts_declared', bool(arts)) else None


def answers_for(checklist: dict, surface_id: str, artifact_id: str | None) -> dict:
    by_surface = checklist.get('requirement_answers') or {}
    return (by_surface.get(surface_id) or {}).get(artifact_id or '') or {}


def artifact_by_id(checklist: dict, artifact_id: str | None) -> dict | None:
    return next((a for a in checklist.get('artifacts') or [] if a['id'] == artifact_id), None)


def assess_pair(checklist: dict, surface_id: str, artifact_id: str | None) -> Assessment:
    surface = R.SURFACES[surface_id]
    if not surface.product_level and removed.is_removed(checklist, artifact_id):
        return Assessment(surface_id, artifact_id, 'not_applicable', removed.REASON)
    artifact = None if surface.product_level else artifact_by_id(checklist, artifact_id)
    return assess(surface, artifact,
                  answers_for(checklist, surface_id,
                              None if surface.product_level else artifact_id))


def assess_checklist(checklist: dict) -> dict[str, list[Assessment]]:
    """Every surface, one assessment per artifact it can take."""
    shape = assess_product(R.SURFACES, declared_artifacts(checklist), {})
    return {sid: [assess_pair(checklist, sid, item.artifact_id)
                  if R.SURFACES[sid].product_level or item.artifact_id is not None
                  and item.status != 'not_applicable' else item
                  for item in items]
            for sid, items in shape.items()}


def sync_entries(doc: dict) -> None:
    """Rewrite every entry's stored applicability from the facts and answers.
    Runs inside the store's write, so the two can never be saved apart."""
    for entry in doc['entries'].values():
        now = assess_pair(doc['checklist'], entry['surface_id'], entry['artifact_id'])
        entry['applicability'] = now.status
        entry['applicability_reason'] = now.reason


def requirement_states(checklist: dict, surface_id: str, artifact_id: str | None,
                       blocked: Any) -> list[dict]:
    """Each requirement that concerns this pair, with its answer. A derived one
    is read off the artifact record and cannot be answered."""
    surface = R.SURFACES[surface_id]
    artifact = artifact_by_id(checklist, artifact_id)
    kind = artifact['kind'] if artifact else None
    given = answers_for(checklist, surface_id, artifact_id)
    out = []
    for req in surface.requirements:
        if req.kinds and kind not in req.kinds:
            continue
        if req.check:
            state = MISSING if req.key in blocked else CONFIRMED
        else:
            answer = given.get(req.key)
            state = CONFIRMED if answer is True else MISSING if answer is False else NOT_ANSWERED
        out.append({'key': req.key, 'label': req.label, 'detail': req.detail,
                    'derived': bool(req.check), 'answer': state})
    return out
