"""Revive of an ended non-Claude session must not pass `trigger_type` twice.

2026-12-04: merge 7379c474 (77661fe2) gave `_revive_non_claude_from_agent_log`
an explicit `trigger_type=entry.get(...)` next to the older
`**_mail_continuation.revival_metadata()`, which also carries `trigger_type`.
Inside an agent-mail continuation scope the call raised TypeError ("got
multiple values for keyword argument 'trigger_type'"), the broad `except`
logged "dispatch failed" and returned None, so every mail wake of an ended
Codex/Qwen session came back 'blocked'. Only the mail e2e parametrization
exercised it; these tests call the revive directly.
"""
from types import SimpleNamespace

import pytest

from tests.test_revive_notify_carry import ar, _project  # noqa: F401


def _row(**extra):
    return dict(session_id='s1', provider='codex', provider_session_id='native1',
                trigger_type='schedule', trigger_id='sched-1', **extra)


def _capture(ar, monkeypatch, row):
    captured = {}
    monkeypatch.setattr(ar, '_load_agent_log', lambda _, **_kw: [row])
    # A plain callable: a duplicated keyword raises TypeError at the call site.
    monkeypatch.setattr(ar, '_dispatch_agent_internal',
                        lambda *a, **kw: captured.update(kw) or 's1')
    return captured


def test_revive_without_mail_scope_uses_the_log_rows_trigger(ar, monkeypatch, tmp_path):
    captured = _capture(ar, monkeypatch, _row())
    assert ar._revive_non_claude_from_agent_log('p1', 's1', 'go', _project(tmp_path)) == 's1'
    assert (captured['trigger_type'], captured['trigger_id']) == ('schedule', 'sched-1')


@pytest.mark.parametrize('row_trigger', ['schedule', '', 'manual'])
def test_revive_inside_mail_scope_dispatches_once_with_the_bound_trigger(
        ar, monkeypatch, tmp_path, row_trigger):
    row = _row()
    row['trigger_type'] = row_trigger
    captured = _capture(ar, monkeypatch, row)
    scope = SimpleNamespace(bound={'trigger_type': 'manual', 'trigger_id': ''})
    monkeypatch.setattr(ar._mail_continuation, 'current', lambda: scope)
    assert ar._revive_non_claude_from_agent_log('p1', 's1', 'go', _project(tmp_path)) == 's1'
    assert (captured['trigger_type'], captured['trigger_id']) == ('manual', '')
