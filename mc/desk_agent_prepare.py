"""Evidence binding and render-to-revision for agent listings (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 5 to 7. `evaluate` is the
one judgement of a stored revision: it re-checks that the stored bytes are
what the current template renders from the stored fields, that every cited
excerpt is present and unaltered, and then runs the lint, telling it which
addresses a person recorded for each `url` field (`desk_agent_addresses`). Prepare, recheck and
export (`desk_agent_export`) all go through it, so a result recorded at one
step cannot be stretched to cover another.

`templates` maps surface id -> `desk_agent_template.Template`. P3 supplies it;
nothing ships here, so with no template the verdict is `unreviewed`.

Writes only through `AgentChannelStore`. No model, network, route or screen.
"""
from __future__ import annotations

from typing import Any, Mapping

from mc import desk_agent_addresses as A
from mc import desk_agent_lint as L
from mc import desk_agent_removed as removed
from mc import desk_agent_schema as S
from mc.core import _log
from mc.desk_agent_store import AgentChannelStore, NotFound
from mc.desk_agent_template import Template

Templates = Mapping[str, Template]


def current_versions(templates: Templates) -> dict:
    """What `desk_agent_projection` needs to call a pass current."""
    return {'linter_version': L.LINTER_VERSION, 'rules_version': L.RULES_VERSION,
            'template_versions': {sid: t.version for sid, t in templates.items()},
            'address_fields': {sid: tuple(f.name for f in t.fields if f.kind == 'url')
                               for sid, t in templates.items()}}


def _bound_evidence(doc: dict, rev: dict, name: str) -> tuple[tuple[str, str], ...] | None:
    """(id, excerpt) records cited for one field, or None if any cited record
    is missing, altered, not bound to this field, or unverifiable."""
    out = []
    for ev_id in rev['field_evidence'].get(name, ()):
        ev = doc['evidence'].get(ev_id)
        if ev is None or S.content_hash(ev['excerpt']) != ev['content_hash']:
            return None
        if name not in ev['field_bindings']:
            return None
        # A browser read is clean only if it found no hidden content, and the
        # P1 record does not keep that. Unknown coverage blocks.
        if ev['source_kind'] != 'owner_provided':
            return None
        out.append((ev_id, ev['excerpt']))
    return tuple(out)


def evaluate(doc: dict, rev: dict, templates: Templates) -> L.LintOutcome:
    """Judge a stored revision as it stands now. Never raises."""
    try:
        entry = doc['entries'][rev['entry_id']]
        if removed.is_removed(doc['checklist'], entry['artifact_id']):
            return L.unreviewed()
        template = templates.get(entry['surface_id'])
        if template is None or template.surface_id != entry['surface_id'] \
                or template.version != rev['template_version']:
            return L.unreviewed()
        if template.render(rev['fields']) != rev['rendered_text'] \
                or S.content_hash(rev['rendered_text']) != rev['content_hash']:
            return L.unreviewed()
        if set(rev['field_evidence']) - set(rev['fields']):
            return L.unreviewed()
        fields = []
        for spec in template.fields:
            evidence = _bound_evidence(doc, rev, spec.name)
            if evidence is None:
                return L.unreviewed(spec.name, 'A04')
            fields.append(L.LintField(spec.name, spec.kind, rev['fields'][spec.name],
                                      spec.required, evidence,
                                      A.recorded(doc, entry, spec.name,
                                                 rev['field_evidence'].get(spec.name, ()))
                                      if spec.kind == 'url' else ()))
        return L.lint(rev['rendered_text'], fields, template.fmt)
    except Exception as e:  # fail closed, and say so
        _log(f'[desk-agent] could not evaluate a revision: {type(e).__name__}', level='warn')
        return L.unreviewed()


def _record(store: AgentChannelStore, templates: Templates, project_id: Any,
            campaign_id: Any, doc: dict, rev: dict) -> tuple[dict, dict]:
    outcome = evaluate(doc, rev, templates)
    return store.record_lint_result(
        project_id, campaign_id, doc['checklist']['revision'], rev['id'],
        result=outcome.result, findings=outcome.findings,
        linter_version=outcome.linter_version, rules_version=outcome.rules_version)


def prepare(store: AgentChannelStore, templates: Templates, project_id: Any, campaign_id: Any,
            expected_revision: Any, entry_id: Any, *, fields: Any,
            field_evidence: Any) -> tuple[dict, dict, dict]:
    """Render typed fields into a new revision and lint it. A refused draft is
    still saved so it can be corrected; it cannot be exported. Returns
    (document, revision, lint result)."""
    doc = store.get_checklist(project_id, campaign_id)
    if doc is None:
        raise NotFound('no agent-listings checklist for this campaign')
    entry = store.find_entry(project_id, campaign_id, entry_id)
    template = templates.get(entry['surface_id'])
    if template is None:
        raise NotFound('no template for this surface')
    clean = S.normalize_revision_fields(fields)
    doc, rev = store.add_revision(
        project_id, campaign_id, expected_revision, entry_id, fields=clean,
        field_evidence=field_evidence, rendered_text=template.render(clean),
        template_version=template.version)
    doc, result = _record(store, templates, project_id, campaign_id, doc, rev)
    return doc, rev, result


def recheck(store: AgentChannelStore, templates: Templates, project_id: Any, campaign_id: Any,
            expected_revision: Any, revision_id: Any) -> tuple[dict, dict]:
    """Lint an existing revision again under the current rules."""
    rev = store.find_revision(project_id, campaign_id, revision_id)
    doc = store.get_checklist(project_id, campaign_id)
    assert doc is not None   # find_revision just read it
    outcome = evaluate(doc, rev, templates)
    return store.record_lint_result(
        project_id, campaign_id, expected_revision, revision_id,
        result=outcome.result, findings=outcome.findings,
        linter_version=outcome.linter_version, rules_version=outcome.rules_version)
