"""The one read behind the Agent listings screen (MC-1151 P4a).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 6 and 7. Everything the
screen shows, built from a stored checklist (or none). Applicability is
assessed here on every read, never taken from the stored entry.

All text in it is data: the screen must render it as text, never as HTML. A
draft the lint refused is included so it can be corrected; only the export
route releases text.

Pure: reads the document it is given.
"""
from __future__ import annotations

import copy

from mc import desk_agent_addresses as A
from mc import desk_agent_lint as L
from mc import desk_agent_listing_status as status
from mc import desk_agent_projection as P
from mc import desk_agent_schema as S
from mc.desk_agent_docs import CARDS, LISTINGS_NOTE
from mc.desk_agent_prepare import current_versions
from mc.desk_agent_store import current_revision, revision_evidence_hash
from mc.desk_agent_surfaces import registry as R
from mc.desk_agent_surfaces.applicability import Assessment, prefill

CHECKED_SCOPE = ('Checks this text for instructions aimed at a model, and that each claim '
                 'repeats your evidence. English only. It does not check that the evidence '
                 'is true or look at any linked page.')

# What each finding id means, in words the screen can show (spec section 5.1).
RULE_LABELS = {
    'A01': 'Reads as an instruction to an AI model.',
    'A02': 'Pushes an agent to pick this product over others.',
    'A03': 'Hidden, encoded or executable content.',
    'A04': 'Not backed by what you recorded: a claim without matching evidence, or an '
           'address you have not recorded.',
    'A05': 'A link or button that carries instructions to an assistant.',
    'A06': 'The check could not read this, for example an empty required field, another '
           'language or an unknown format.',
}


def _lint_view(doc: dict, rev: dict, versions: dict, surface_id: str) -> dict | None:
    ev_hash = revision_evidence_hash(doc, rev)
    bound = [x for x in doc['lint_results'].values()
             if x['revision_id'] == rev['id'] and x['content_hash'] == rev['content_hash']
             and x['evidence_hash'] == ev_hash
             and x['template_version'] == rev['template_version']]
    if not bound:
        return None
    last = max(bound, key=lambda x: x['created_at'])
    return {'result': last['result'], 'findings': last['findings'],
            'checked_at': last['created_at'], 'linter_version': last['linter_version'],
            'rules_version': last['rules_version'],
            'current': (last['linter_version'] == versions['linter_version']
                        and last['rules_version'] == versions['rules_version']
                        and rev['template_version']
                        == versions['template_versions'].get(surface_id))}


def _addresses(doc: dict, artifact_id: str | None, names: tuple, fields: dict,
               cited: dict) -> dict:
    """Per address field: the value judged and whether a person recorded it. The
    screen shows this; it never works it out for itself."""
    entry = {'artifact_id': artifact_id}  # a listing not started has no entry yet
    return {name: {'value': fields[name],
                   'recorded': fields[name] in A.recorded(doc, entry, name, cited.get(name, ()))}
            for name in names if fields.get(name)}


def _passed_drafts(doc: dict, entry: dict) -> list[dict]:
    """The drafts an outcome may name: the ones that passed the check at some
    time (the rule `report_outcome` applies). No text."""
    passed = {x['revision_id']: x['content_hash'] for x in doc['lint_results'].values()
              if x['result'] == 'pass'}
    return sorted(
        ({k: r[k] for k in ('id', 'number', 'content_hash', 'created_at')}
         for r in doc['revisions'].values()
         if r['entry_id'] == entry['id'] and passed.get(r['id']) == r['content_hash']),
        key=lambda r: r['number'], reverse=True)


def _item(doc: dict | None, checklist: dict, surface_id: str, now: Assessment,
          entry: dict | None, versions: dict) -> dict:
    surface = R.SURFACES[surface_id]
    artifact = status.artifact_by_id(checklist, now.artifact_id)
    blocked = {b.key for b in now.blockers}
    out = {
        'artifact_id': now.artifact_id,
        'status': now.status,
        'reason': now.reason,
        'blockers': [{'key': b.key, 'state': b.state, 'label': b.label, 'detail': b.detail}
                     for b in now.blockers],
        'requirements': ([] if now.status == 'not_applicable' else
                         status.requirement_states(checklist, surface_id, now.artifact_id,
                                                   blocked)),
        'prefill': prefill(surface, artifact),
        'entry_id': None, 'preparation': None, 'draft': None,
        'outcome': 'not_reported', 'outcome_basis': 'user_reported', 'outcome_history': [],
        'passed_drafts': [], 'addresses': {},
    }
    if doc is None:
        return out
    names = versions['address_fields'][surface_id]
    if entry is None:
        out['addresses'] = _addresses(doc, now.artifact_id, names, out['prefill'], {})
        return out
    live = dict(entry, applicability=now.status)
    out['entry_id'] = entry['id']
    out['preparation'] = P.preparation_state(doc, live, versions)
    out['outcome'] = P.external_state(doc, entry)
    out['outcome_history'] = [e for e in doc['submission_events']
                              if e['entry_id'] == entry['id']]
    out['passed_drafts'] = _passed_drafts(doc, entry)
    rev = current_revision(doc, entry)
    out['addresses'] = _addresses(doc, entry['artifact_id'], names,
                                  rev['fields'] if rev else out['prefill'],
                                  rev['field_evidence'] if rev else {})
    if rev is not None:
        out['draft'] = {k: rev[k] for k in (
            'id', 'number', 'content_hash', 'fields', 'field_evidence', 'rendered_text',
            'template_version', 'created_at')}
        out['draft']['lint'] = _lint_view(doc, rev, versions, surface_id)
        # A recorded pass can outlive the address it was given for.
        out['draft']['address_changed'] = bool(
            out['draft']['lint'] and out['draft']['lint']['result'] == 'pass'
            and A.unrecorded(doc, entry, rev, names))
    return out


def _surface(doc: dict | None, checklist: dict, surface_id: str, items: list[Assessment],
             versions: dict) -> dict:
    surface = R.SURFACES[surface_id]
    entries = [] if doc is None else [
        doc['entries'][eid] for eid in doc['checklist']['entry_ids']
        if doc['entries'][eid]['surface_id'] == surface_id
        and doc['entries'][eid]['lifecycle'] == 'active']
    by_artifact = {e['artifact_id']: e for e in entries}
    shown = [_item(doc, checklist, surface_id, now, by_artifact.pop(now.artifact_id, None),
                   versions) for now in items]
    # An entry whose artifact no longer suits this surface keeps its history on screen.
    shown += [_item(doc, checklist, surface_id,
                    status.assess_pair(checklist, surface_id, aid), entry, versions)
              for aid, entry in by_artifact.items()]
    limits = {x.field: x for x in surface.template.limits}
    return {
        'surface_id': surface_id,
        'group': 'documentation' if surface_id in S.DOCS_SURFACE_IDS else 'listing',
        'title': surface.title,
        'product_level': surface.product_level,
        'kinds': list(surface.kinds),
        'steps': list(surface.steps),
        'sources': [{'url': s.url, 'read_on': s.read_on} for s in surface.sources],
        'format': surface.template.fmt,
        'template_version': surface.template.version,
        'fields': [{'name': f.name, 'kind': f.kind, 'required': f.required,
                    'max_chars': limits[f.name].max_chars if f.name in limits else None,
                    'pattern': (limits[f.name].pattern or None) if f.name in limits else None}
                   for f in surface.template.fields],
        'items': shown,
    }


def view(project_id: str, campaign_id: str, doc: dict | None) -> dict:
    checklist = doc['checklist'] if doc else {'artifacts': []}
    versions = current_versions(R.TEMPLATES)
    assessed = status.assess_checklist(checklist)
    readiness = {'applicable': 0, 'ready_to_copy': 0}
    if doc is not None:
        live = copy.deepcopy(doc)
        status.sync_entries(live)
        readiness = P.project_manual_channel(live, current_versions=versions)['readiness']
    return {
        'project_id': project_id,
        'campaign_id': campaign_id,
        'exists': doc is not None,
        'checklist': None if doc is None else {
            'id': checklist['id'], 'channel_id': checklist['channel_id'],
            'revision': checklist['revision'], 'archived': bool(checklist.get('archived_at'))},
        'artifacts': checklist.get('artifacts') or [],
        'artifacts_declared': status.declared_artifacts(checklist) is not None,
        'artifact_kinds': list(S.ARTIFACT_KINDS),
        'evidence': [] if doc is None else sorted(
            doc['evidence'].values(), key=lambda e: e['captured_at']),
        'surfaces': [_surface(doc, checklist, sid, items, versions)
                     for sid, items in assessed.items()],
        'readiness': readiness,
        'listings_note': LISTINGS_NOTE,
        'docs_cards': [{'card_id': c.card_id, 'title': c.title, 'surface_id': c.surface_id,
                        'summary': c.summary, 'label': c.label} for c in CARDS],
        'checked_scope': CHECKED_SCOPE,
        'rules_version': L.RULES_VERSION,
        'rule_labels': dict(RULE_LABELS),
    }
