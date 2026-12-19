"""The line a finished-agent callback adds so the spawner can record whether the
work was accepted or sent back (learning plan step 2).

Built only from facts fixed when the child session was made: the callback is
rebuilt on replay and must come out the same. Empty when outcome records are
off, and for a child with no branch of its own, where the review route has
nothing to record against.
"""
from __future__ import annotations

from mc import state
from mc.merge_review_gate import BRANCH_PREFIX, REASONS


def line(child: dict) -> str:
    if state.CONFIG.get('learning_outcomes_enabled') is not True:
        return ''
    sid, pid = child.get('session_id'), child.get('project_id')
    if (not sid or not pid or not child.get('_worktree_isolated')
            or child.get('_worktree_borrowed')):
        return ''
    reasons = ' | '.join(REASONS)
    return (f'\n\nOnce you have reviewed {BRANCH_PREFIX}{sid}, record the verdict: '
            f'POST /api/project/{pid}/agent/{sid}/review '
            f'{{"sha": "<full tip sha of that branch>", "verdict": "pass" (accepted) or '
            f'"changes_requested" (sent back), "reason": "<sent back only: {reasons}>"}}. '
            f'A pass also opens the merge gate for that commit, so record one only '
            f'for a diff you read.')
