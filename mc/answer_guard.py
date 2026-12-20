"""Stale-answer guard for `/agent/followup` (answer-in-place, decision D3).

The overview (Waiting-on-you, Floor) shows a question or plan card from a poll
that can be seconds old. If the agent was answered elsewhere in the meantime
(chat, email, another tab) the click would arrive at `/agent/followup` as an
ordinary new message and be delivered to an agent that had already moved on.

The overview therefore sends `expect` in the body:

    {"kind": "question", "question_id": "<hex>"}   # that exact question
    {"kind": "plan", "plan_id": "<hash>"}          # that exact plan text

and the route refuses with 409 when it is no longer pending. Callers that send
no `expect` (the chat form, the emailed-question relay) never reach this module
and behave exactly as before.

Pure: reads the session dict, never mutates it, never raises on odd input.
"""
from __future__ import annotations

from typing import Any

from mc.pending_view import plan_id as _plan_id

KINDS = ('question', 'plan')


def parse(raw: Any) -> dict[str, str] | None:
    """Normalise a request's `expect` value, or None when it is malformed."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get('kind')
    if kind == 'plan':
        pid = raw.get('plan_id')
        if isinstance(pid, str) and pid.strip():
            return {'kind': 'plan', 'plan_id': pid.strip()}
        return None
    if kind == 'question':
        qid = raw.get('question_id')
        if isinstance(qid, str) and qid.strip():
            return {'kind': 'question', 'question_id': qid.strip()}
    return None


def check(session: Any, expect: dict[str, str]) -> str | None:
    """None when `expect` is still pending on `session`, else a short reason."""
    if not isinstance(session, dict):
        return 'session is gone'
    if expect['kind'] == 'plan':
        if not session.get('waiting_for_plan_approval'):
            return 'plan is no longer awaiting approval'
        # A plan is identified by its text: a revised plan is a different plan,
        # and approving it needs the text of THAT plan to have been shown.
        if _plan_id(session) != expect['plan_id']:
            return 'the plan changed'
        return None
    if not session.get('waiting_for_question'):
        return 'question is no longer pending'
    pending = session.get('pending_questions')
    if isinstance(pending, list):
        for q in pending:
            if isinstance(q, dict) and q.get('question_id') == expect['question_id']:
                return None
    return 'question is no longer pending'
