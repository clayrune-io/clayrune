"""The only way agent-facing text leaves the Desk (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 6.3. `export_revision`
returns the exact bytes of one revision, and only when ALL of these hold for
those bytes right now:

  * the caller names the revision id and its content hash;
  * it is the entry's current revision, the entry is active and applicable and
    the checklist is not archived;
  * a stored lint result bound to these bytes, this evidence and the current
    linter, rules and template versions says `pass`;
  * running the check again now also says `pass`.

`refuse` and `unreviewed` both block. There is no force, override or
approval argument: a campaign approval cannot release refused text. P4's
route must call this and send what it returns, nothing re-rendered.

Read only.
"""
from __future__ import annotations

from typing import Any

from mc import desk_agent_lint as L
from mc import desk_agent_schema as S
from mc.desk_agent_prepare import Templates, evaluate
from mc.desk_agent_store import AgentChannelStore, revision_evidence_hash


class ExportBlocked(Exception):
    """`reason` is a stable code; `findings` point at fields. Neither carries
    the text."""

    def __init__(self, reason: str, findings: list | None = None):
        self.reason = reason
        self.findings = findings or []
        super().__init__(f'export blocked: {reason}')


def _stored_verdict(doc: dict, rev: dict) -> str | None:
    """Verdict of the newest recorded result that is still bound to everything
    current. Results are appended, so the last one is the newest."""
    evidence_hash = revision_evidence_hash(doc, rev)
    bound = [x for x in doc['lint_results'].values()
             if x['revision_id'] == rev['id']
             and x['content_hash'] == rev['content_hash']
             and x['evidence_hash'] == evidence_hash
             and x['template_version'] == rev['template_version']
             and x['linter_version'] == L.LINTER_VERSION
             and x['rules_version'] == L.RULES_VERSION]
    if not bound:
        return None
    newest = max(x['created_at'] for x in bound)
    results = {x['result'] for x in bound if x['created_at'] == newest}
    return 'pass' if results == {'pass'} else sorted(results - {'pass'})[0]


def export_revision(store: AgentChannelStore, templates: Templates, project_id: Any,
                    campaign_id: Any, revision_id: Any, content_hash: Any) -> bytes:
    rev = store.find_revision(project_id, campaign_id, revision_id)
    doc = store.get_checklist(project_id, campaign_id)
    if doc is None:
        raise ExportBlocked('missing')
    if not S.hash_ok(content_hash) or content_hash != rev['content_hash']:
        raise ExportBlocked('hash_mismatch')
    entry = doc['entries'][rev['entry_id']]
    if doc['checklist'].get('archived_at'):
        raise ExportBlocked('archived')
    if entry['lifecycle'] != 'active' or entry['applicability'] != 'applicable':
        raise ExportBlocked('entry_not_applicable')
    if rev['number'] != entry['draft_revision']:
        raise ExportBlocked('stale_revision')
    verdict = _stored_verdict(doc, rev)
    if verdict is None:
        raise ExportBlocked('not_checked')
    now = evaluate(doc, rev, templates)
    if now.result != 'pass':
        raise ExportBlocked(now.result, now.findings)
    if verdict != 'pass':
        raise ExportBlocked(verdict)
    data = rev['rendered_text'].encode('utf-8')
    if S.content_hash(data.decode('utf-8')) != content_hash:
        raise ExportBlocked('hash_mismatch')
    return data
