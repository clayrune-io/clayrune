"""Caller checks shared by direct jobs and approved harness dispatch."""
from flask import jsonify

from mc import caller_attribution


def refuse_foreign_caller(caller: caller_attribution.Attribution | None, session_id: str):
    if caller and caller.status in caller_attribution.AGENT_STATUSES and caller.session_id != session_id:
        return jsonify({'error': 'a managed caller can only start jobs for its own session'}), 403
    return None


def refuse_unresolved_manual(caller: caller_attribution.Attribution | None, session: dict):
    if caller and caller.status == caller_attribution.UNAVAILABLE and session.get('trigger_type') == 'manual':
        return jsonify({'error': 'Could not verify the caller for this manual chat.'}), 403
    return None
