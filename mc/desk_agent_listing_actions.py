"""The changes the Agent listings screen makes (MC-1151 P4a).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 6 and 7. The rules a route
must not be able to skip live here, over the P1 store, the P2 gate and the P3
surfaces:

  * no caller states whether a surface applies; `assess` does, and it runs
    inside the same write as the fact or answer that changed it;
  * text leaves only through `export_revision`, and then only if the surface
    still applies as assessed right now;
  * an outcome names the exact bytes of a draft that once passed the check.

Who may call is the route's business (`mc/blueprints/desk_agent_routes.py`).
"""
from __future__ import annotations

from typing import Any

from mc import desk_agent_listing_status as status
from mc import desk_agent_prepare as prep
from mc import desk_agent_removed as removed
from mc import desk_agent_schema as S
from mc.desk_agent_export import ExportBlocked, export_revision
from mc.desk_agent_store import AgentChannelStore, NotFound
from mc.desk_agent_surfaces import registry as R
from mc.desk_agent_surfaces.applicability import prefill

EXPORT_MESSAGES = {
    'missing': 'This campaign has no checklist.',
    'hash_mismatch': 'This is not the text of that draft. Reload and try again.',
    'archived': 'This checklist is archived.',
    'entry_not_applicable': 'This surface does not apply yet.',
    'stale_revision': 'There is a newer draft. Reload and copy that one.',
    'not_checked': 'This draft has not been checked under the current rules. Check it again.',
    'refuse': 'The check refused this draft.',
    'unreviewed': 'The check could not clear this draft.',
}


class Refused(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409):
        self.code = code
        self.status_code = status_code
        super().__init__(message)


def _checklist(store: AgentChannelStore, project_id: Any, campaign_id: Any) -> dict:
    doc = store.get_checklist(project_id, campaign_id)
    if doc is None:
        raise NotFound('no agent-listings checklist for this campaign')
    return doc


def _pair(doc: dict, surface_id: Any, artifact_id: Any) -> tuple[Any, dict | None]:
    """(surface, artifact) for a listing; (surface, None) for a documentation card."""
    surface = R.SURFACES[S.require_choice('surface_id', surface_id, S.SURFACE_IDS)]
    if surface.product_level:
        if artifact_id is not None:
            raise S.SchemaError('artifact_id: this surface is about the whole product')
        return surface, None
    S.require_own_id('artifact', artifact_id)
    artifact = status.artifact_by_id(doc['checklist'], artifact_id)
    if artifact is None:
        raise NotFound('artifact not found in this checklist')
    if artifact['kind'] not in surface.kinds:
        raise Refused('not_applicable',
                      status.assess_pair(doc['checklist'], surface_id, artifact_id).reason)
    return surface, artifact


def set_artifacts(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                  checklist_revision: Any, artifacts: Any) -> dict:
    return store.set_artifacts(project_id, campaign_id, checklist_revision, artifacts,
                               derive=status.sync_entries)


def open_listing(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                 surface_id: Any, artifact_id: Any) -> dict:
    """Select a surface: creates its entry once, and returns it thereafter."""
    _pair(_checklist(store, project_id, campaign_id), surface_id, artifact_id)
    _doc, entry = store.open_entry(project_id, campaign_id, surface_id, artifact_id,
                                   derive=status.sync_entries)
    return entry


def answer_requirements(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                        checklist_revision: Any, surface_id: Any, artifact_id: Any,
                        answers: Any) -> dict:
    """True confirms, False records it as missing, None clears the answer."""
    doc = _checklist(store, project_id, campaign_id)
    surface, artifact = _pair(doc, surface_id, artifact_id)
    kind = artifact['kind'] if artifact else None
    askable = {r.key for r in surface.requirements
               if not r.check and (not r.kinds or kind in r.kinds)}
    if not isinstance(answers, dict) or not answers:
        raise S.SchemaError('answers: must map requirement names to true, false or null')
    if set(answers) - askable:
        raise S.SchemaError('answers: names a requirement this surface does not ask for')
    if any(v is not None and type(v) is not bool for v in answers.values()):
        raise S.SchemaError('answers: values must be true, false or null')
    return store.set_requirement_answers(project_id, campaign_id, checklist_revision,
                                         surface_id, artifact_id, answers,
                                         derive=status.sync_entries)


def prepare_draft(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                  checklist_revision: Any, entry_id: Any, fields: Any,
                  field_evidence: Any) -> tuple[dict, dict, dict]:
    """A field left out takes the recorded artifact fact, or stays empty."""
    entry = store.find_entry(project_id, campaign_id, entry_id)
    checklist = _checklist(store, project_id, campaign_id)['checklist']
    now = status.assess_pair(checklist, entry['surface_id'], entry['artifact_id'])
    if now.status == 'not_applicable':
        raise Refused('not_applicable', now.reason)
    surface = R.SURFACES[entry['surface_id']]
    if not isinstance(fields, dict):
        raise S.SchemaError('fields: must be an object of field name to text')
    if set(fields) - {f.name for f in surface.template.fields}:
        raise S.SchemaError('fields: names a field this surface does not have')
    artifact = status.artifact_by_id(checklist, entry['artifact_id'])
    return prep.prepare(store, R.TEMPLATES, project_id, campaign_id, checklist_revision,
                        entry_id, fields=prefill(surface, artifact, fields),
                        field_evidence={} if field_evidence is None else field_evidence)


def recheck_draft(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                  checklist_revision: Any, revision_id: Any) -> tuple[dict, dict]:
    rev = store.find_revision(project_id, campaign_id, revision_id)
    doc = _checklist(store, project_id, campaign_id)
    entry = doc['entries'][rev['entry_id']]
    if removed.is_removed(doc['checklist'], entry['artifact_id']):
        raise Refused('not_applicable', removed.REASON)
    return prep.recheck(store, R.TEMPLATES, project_id, campaign_id, checklist_revision,
                        revision_id)


def export_draft(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                 revision_id: Any, content_hash: Any) -> bytes:
    data = export_revision(store, R.TEMPLATES, project_id, campaign_id, revision_id,
                           content_hash)
    # The gate trusts the stored applicability. Assess again, in case the
    # surface's own requirements changed since it was stored.
    doc = _checklist(store, project_id, campaign_id)
    entry = doc['entries'][doc['revisions'][revision_id]['entry_id']]
    now = status.assess_pair(doc['checklist'], entry['surface_id'], entry['artifact_id'])
    if now.status != 'applicable':
        raise ExportBlocked('entry_not_applicable')
    return data


def blocked_detail(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                   revision_id: Any, blocked: ExportBlocked) -> dict:
    """The refusal body: a reason, a sentence and the field findings."""
    doc = store.get_checklist(project_id, campaign_id)
    findings = blocked.findings
    message = EXPORT_MESSAGES.get(blocked.reason, 'This draft cannot be copied.')
    rev = (doc or {}).get('revisions', {}).get(revision_id)
    if doc and rev:
        if not findings:
            stored = [x for x in doc['lint_results'].values()
                      if x['revision_id'] == revision_id]
            if stored:
                findings = max(stored, key=lambda x: x['created_at'])['findings']
        entry = doc['entries'][rev['entry_id']]
        if removed.is_removed(doc['checklist'], entry['artifact_id']):
            message = f'This cannot be copied. {removed.REASON}'
        elif blocked.reason == 'entry_not_applicable':
            why = status.assess_pair(doc['checklist'], entry['surface_id'],
                                     entry['artifact_id'])
            if why.status != 'applicable':
                message = f'{message} {why.reason}'
    return {'error': 'export_blocked', 'reason': blocked.reason, 'message': message,
            'findings': findings}


def report_outcome(store: AgentChannelStore, project_id: Any, campaign_id: Any,
                   checklist_revision: Any, entry_id: Any, revision_id: Any,
                   content_hash: Any, *, outcome: Any, listing_url: Any, reason: Any,
                   supersedes: Any) -> tuple[dict, dict]:
    rev = store.find_revision(project_id, campaign_id, revision_id)
    if content_hash != rev['content_hash']:
        raise Refused('hash_mismatch', 'This is not the text of that draft. Reload and try again.')
    doc = _checklist(store, project_id, campaign_id)
    if not any(x['revision_id'] == revision_id and x['result'] == 'pass'
               and x['content_hash'] == rev['content_hash']
               for x in doc['lint_results'].values()):
        raise Refused('never_passed', 'This draft never passed the check, so it could not '
                                      'have been copied from here.')
    return store.append_submission_event(
        project_id, campaign_id, checklist_revision, entry_id, revision_id, outcome=outcome,
        listing_url=listing_url, reason=reason, supersedes=supersedes)
