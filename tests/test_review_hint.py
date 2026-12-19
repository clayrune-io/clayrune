"""The verdict line on a finished-agent callback (mc/review_hint.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mc import state  # noqa: E402
from mc.delegation_delivery import callback_payload  # noqa: E402

CHILD = {'session_id': 'abc123', 'project_id': 'p', '_worktree_isolated': True,
         'task': 't', 'status': 'completed'}


def _message(child):
    return callback_payload(child, 'done', 'abc123:turn:1')['message']


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setitem(state.CONFIG, 'learning_outcomes_enabled', True)


def test_flag_off_leaves_the_callback_as_it_was(monkeypatch):
    monkeypatch.setitem(state.CONFIG, 'learning_outcomes_enabled', False)
    assert _message(CHILD).endswith('do not re-dispatch it.')


def test_the_line_names_the_exact_call(on):
    message = _message(CHILD)
    assert 'POST /api/project/p/agent/abc123/review' in message
    assert 'changes_requested' in message and 'evidence does not show the claim' in message
    assert 'opens the merge gate' in message
    assert message.startswith('[dispatched agent finished] ')


@pytest.mark.parametrize('extra', [{'_worktree_isolated': False}, {'_worktree_borrowed': True}])
def test_no_line_for_a_child_with_no_branch_of_its_own(on, extra):
    assert _message(dict(CHILD, **extra)).endswith('do not re-dispatch it.')
