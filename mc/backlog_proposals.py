"""Agent attribution and proposal rules for backlog writes.

An attended agent adds ordinary work. Other agent callers add `proposed`
items. Both carry server-derived `proposed_by` attribution. Caller detection
uses the same checks as `mc.human_only_gate`, and the session comes from the
same OS lookup that `/agent/dispatch` uses for the spawner.

Proposals become live work through the dashboard Accept route or a status
PATCH from an attended agent. `is_proposed()` identifies work still awaiting
acceptance. The status validator reserves `proposed` for the server.
"""
from __future__ import annotations

from flask import jsonify, request

PROPOSED = 'proposed'
DISMISSED = 'dismissed'
SOURCE = 'agent'


def is_proposed(item) -> bool:
    """True while a listed item awaits acceptance into live work."""
    return isinstance(item, dict) and item.get('status') == PROPOSED


def is_dismissed(item) -> bool:
    """A closed proposal a person turned down (status done, done_reason dismissed)."""
    return isinstance(item, dict) and item.get('done_reason') == DISMISSED


def is_work(item) -> bool:
    """False for an item nobody has accepted, or one a person dismissed."""
    return not is_proposed(item) and not is_dismissed(item)


def _non_human_caller() -> bool:
    # Composed exactly as mc.human_only_gate.refuse_non_human composes it.
    from mc.project_safety_settings import is_agent_caller
    from mc.unattended import is_unattended_caller
    return bool(is_unattended_caller() or is_agent_caller())


def _caller_session() -> tuple[str, dict]:
    """(session_id, session record) the request descends from, or ('', {})."""
    from mc import dispatch_lineage, state
    sid = dispatch_lineage.attributed_caller_session(
        request, state.agent_sessions, state.tracked_processes)
    session = state.agent_sessions.get(sid) if sid else None
    return sid, (session if isinstance(session, dict) else {})


def proposer_from_request() -> dict | None:
    """`proposed_by` for the current request, or None when a person is calling.

    Fails closed: a caller with no Origin that the OS cannot name is still an
    agent (an unattributed curl), recorded with an empty session_id and
    attended False.
    """
    if not _non_human_caller():
        return None
    sid, session = _caller_session()
    return {
        'kind': 'agent',
        'session_id': sid,
        'agent_name': str((session.get('character') or {}).get('agent_name') or ''),
        'attended': session.get('trigger_type') == 'manual',
    }


def stamp_agent_item(item: dict, proposer: dict, status: str) -> None:
    """Record server-derived attribution and reserve live status for attended adds."""
    item['status'] = status if proposer['attended'] else PROPOSED
    item['source'] = SOURCE
    item['proposed_by'] = proposer


def refuse_proposal_patch(item: dict, data: dict):
    """A (response, status) to return from PATCH, or None to carry on.

    An attended agent can move a proposal to live work. Other callers need
    dashboard Accept for that transition. The dashboard and the original
    agent can still edit or close a proposal.
    """
    if not is_proposed(item):
        return None
    proposer = proposer_from_request()
    if data.get('status') in ('open', 'in_progress', 'blocked'):
        if proposer and proposer['attended']:
            return None
        return jsonify({'error': 'proposed item: use dashboard Accept or change '
                                 'the status from an attended agent session',
                        'status': PROPOSED}), 409
    if proposer is None:
        return None
    sid = proposer['session_id']
    owner = ((item.get('proposed_by') or {}).get('session_id') or '')
    if not sid or sid != owner:
        return jsonify({'error': 'proposed item: only the agent that proposed it '
                                 'or a person can change it'}), 403
    return None
