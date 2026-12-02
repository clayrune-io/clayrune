"""The incognito registry must not leak marks from one test into the next.

The suite shares one CLAYRUNE_HOME, and a mark there takes a conversation out
of memory. Before `conftest._isolated_incognito_registry`, a test that ran an
incognito chat with transcript id `c1` left `c1` marked for every later test
and every later run, and tests/test_habit_report.py's reconciler tests (which
use `c1`) then saw nothing to scribe.

The two tests below make the same mark. Whichever runs second fails without
the fixture, in either order.
"""

from mc import agent_runtime, off_record


def _mark_and_check():
    assert agent_runtime._load_incognito_registry() == {}
    assert not off_record.is_off_record({'claude_session_id': 'c1'})
    agent_runtime.mark_transcript_incognito('c1')
    assert off_record.is_off_record({'claude_session_id': 'c1'})


def test_registry_starts_empty_first():
    _mark_and_check()


def test_registry_starts_empty_second():
    _mark_and_check()
