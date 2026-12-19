"""One number per session, from its outcome record.

Starts at 1.0 and loses points for what went wrong; floor 0. A field that is
unknown takes nothing off, so a record with many unknowns scores high: compare
only like with like (same engine). A message a person typed is counted as a
correction, which overstates: not every follow-up is one.
"""
from __future__ import annotations

WEIGHTS = {
    'human_message': 0.15,
    'retry': 0.05,
    'ended_in_error': 0.5,
    'reverted': 0.5,
    'sent_back': 0.25,
}


def weights(config=None) -> dict:
    """The defaults with `learning_score_weights` from config laid over them."""
    out = dict(WEIGHTS)
    set_ = (config or {}).get('learning_score_weights')
    if isinstance(set_, dict):
        out.update({k: float(v) for k, v in set_.items()
                    if k in out and isinstance(v, (int, float)) and v >= 0})
    return out


def score(record: dict, followup: dict | None = None, config=None) -> float:
    w = weights(config)
    value = 1.0
    value -= w['human_message'] * (record.get('human_messages') or 0)
    value -= w['retry'] * (record.get('retries') or 0)
    if record.get('end_state') == 'error':
        value -= w['ended_in_error']
    if (followup or {}).get('reverted'):
        value -= w['reverted']
    if record.get('sent_back'):
        value -= w['sent_back']
    return round(max(0.0, value), 4)
