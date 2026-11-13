"""What the overview may show of a session that is waiting on the human.

`/api/floor/pending` returns this for every session `_figure_state` calls
'asking'. It is deliberately a SEPARATE, trimmed view: `/api/projects`
`live_agent` also feeds the Beacon digest, and question text must not leak
there. Only the fields a card needs survive; everything else on the raw
AskUserQuestion / mc:question payload is dropped.

When a cap bites (text clipped, options or questions dropped) the entry is
flagged `trimmed: true`. The overview builds the agent's answer from this text,
so a card showing a clipped question must not answer it: it falls back to
"Open" and the chat, which holds the full text.

Never raises: a malformed entry is skipped, a session with nothing renderable
yields None (the overview then falls back to "Open").
"""
from __future__ import annotations

from typing import Any

MAX_QUESTIONS = 8
MAX_OPTIONS = 12
MAX_QUESTION_CHARS = 2000
MAX_HEADER_CHARS = 200
MAX_LABEL_CHARS = 200
MAX_DESC_CHARS = 500


def _s(v: Any, n: int, cut: list) -> str:
    if not isinstance(v, str):
        return ''
    if len(v) > n:
        cut.append(1)
    return v[:n]


def _option(o: Any, cut: list) -> dict[str, str] | None:
    if isinstance(o, str):
        o = {'label': o}
    if not isinstance(o, dict):
        return None
    label = _s(o.get('label'), MAX_LABEL_CHARS, cut)
    if not label:
        return None
    return {'label': label, 'description': _s(o.get('description'), MAX_DESC_CHARS, cut)}


def _question(q: Any, cut: list) -> dict[str, Any] | None:
    if not isinstance(q, dict):
        return None
    text = _s(q.get('question'), MAX_QUESTION_CHARS, cut)
    if not text:
        return None
    opts = q.get('options')
    options = []
    if isinstance(opts, list):
        for i, o in enumerate(opts):
            if len(options) >= MAX_OPTIONS:
                cut.append(1)
                break
            c = _option(o, cut)
            if c:
                options.append(c)
    return {'header': _s(q.get('header'), MAX_HEADER_CHARS, cut), 'question': text,
            'multiSelect': bool(q.get('multiSelect')), 'options': options}


def view(session: Any, plan_file_exists: bool = False) -> dict[str, Any] | None:
    """Trimmed pending payload for one asking session, or None."""
    if not isinstance(session, dict):
        return None
    if session.get('waiting_for_plan_approval'):
        return {'kind': 'plan', 'has_plan_file': bool(plan_file_exists)}
    if not session.get('waiting_for_question'):
        return None
    pending = session.get('pending_questions')
    if not isinstance(pending, list):
        return None
    entries = [e for e in pending if isinstance(e, dict)]
    if not entries:
        return None
    newest = entries[-1]
    qid = newest.get('question_id')
    if not isinstance(qid, str) or not qid:
        return None
    raw = newest.get('questions')
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return None
    cut: list = []
    questions = []
    for q in raw:
        if len(questions) >= MAX_QUESTIONS:
            cut.append(1)
            break
        c = _question(q, cut)
        if c:
            questions.append(c)
    if not questions:
        return None
    return {'kind': 'question', 'question_id': qid, 'questions': questions,
            'pending_count': len(entries), 'trimmed': bool(cut)}
