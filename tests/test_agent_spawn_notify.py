"""MC-946 — a dispatched agent must be able to wake its spawner.

The failure this pins is behavioural, not a crash: an agent that dispatches
another agent over HTTP used to get no signal when the child finished, so it
would say "I'll report back when it returns" and then go permanently quiet.
Nothing errored; the promise simply had no trigger behind it. These tests hold
the three pieces that make the trigger real — the id is accepted, it is stored
on the session, and completion delivers a message back.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mc.state as state  # noqa: E402

state.CONFIG.setdefault('port', 5199)

from mc.blueprints import agent_routes as ar  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_scribe(monkeypatch):
    """`_log_agent_completion` runs the Scribe memory capture, which is a real
    `claude -p --model haiku` call once any earlier test has imported `server`
    and wired `_scribe_call`. Measured 2026-09-15: 3 real model calls when this
    file ran after test_one_process_per_conversation.py."""
    monkeypatch.setattr(ar, '_write_session_memory', lambda *a, **k: True)


def test_dispatch_accepts_notify_session_kwarg():
    """The plumbing is only real if the internal entry point takes it."""
    import inspect
    sig = inspect.signature(ar._dispatch_agent_internal)
    assert 'notify_session' in sig.parameters
    # Optional, so every existing caller (scheduler, hivemind, revive) keeps
    # working untouched — a required arg here would break all of them.
    assert sig.parameters['notify_session'].default == ''


def test_roster_tells_agents_the_callback_exists(tmp_path, monkeypatch):
    """A capability no agent is told about is a capability nobody uses.

    Dave reached for the in-process Agent tool specifically because he believed
    HTTP dispatch could not notify him. The roster block is where that belief
    is formed, so it has to carry the correction.
    """
    # No hired type with a name, no roster. Bring one, or the result depends
    # on ~/.claude/agents of the computer the tests run on.
    agents = tmp_path / 'agents'
    agents.mkdir()
    (agents / 'sample.md').write_text(
        '---\nname: sample\nagent_name: Sample\ndescription: A sample type\n---\nYou help.\n',
        encoding='utf-8')
    monkeypatch.setattr('mc.characters.GLOBAL_AGENTS_DIR', agents)
    text = ar._roster_block({'id': 'mission_control'}, 5199, 'sess-abc-123')
    assert 'notify_session' in text
    # The agent's OWN id is interpolated — telling it the parameter exists
    # without telling it what to put there is what leaves it guessing.
    assert 'sess-abc-123' in text


def test_completion_notifies_spawner(monkeypatch):
    sent = {}

    def fake_notify(project_id, notify_sid, child, summary):
        sent['project_id'] = project_id
        sent['notify_sid'] = notify_sid
        sent['summary'] = summary

    monkeypatch.setattr(ar, '_notify_agent_spawner', fake_notify)
    session = {
        'project_id': 'mission_control',
        'session_id': 'child-1',
        '_notify_session': 'parent-1',
        'status': 'completed',
        'task': 'run the tests',
        'log_lines': ['hello', 'all 14 tests passed'],
    }
    try:
        ar._log_agent_completion(session)
    except Exception:
        # Completion does plenty besides this hook (agent_log, memory, telemetry)
        # and any of it may fail in a bare test env. The notification fires
        # before that work, so the assertion below is still the real check.
        pass
    assert sent.get('notify_sid') == 'parent-1'
    assert sent.get('project_id') == 'mission_control'


def test_no_self_notify_and_no_notify_when_unset(monkeypatch):
    """Two ways this could misfire: notifying nobody, or notifying itself.

    Self-notification would be a live agent posting a message into its own
    chat at completion — a loop, and the kind that looks like the agent has
    started talking to itself.
    """
    calls = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda *a, **k: calls.append(a))

    for sess in (
        {'project_id': 'p', 'session_id': 's1', 'status': 'completed',
         'log_lines': ['x']},                      # no _notify_session at all
        {'project_id': 'p', 'session_id': 's1', '_notify_session': 's1',
         'status': 'completed', 'log_lines': ['x']},  # points at itself
    ):
        try:
            ar._log_agent_completion(dict(sess))
        except Exception:
            pass
    assert calls == []


def test_incognito_child_does_not_notify(monkeypatch):
    """Incognito is a promise that the session leaves no trace in MC.

    A callback carrying its task and final answer into another chat would be
    exactly such a trace, so the existing incognito early-return must keep
    winning over the notification.
    """
    calls = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda *a, **k: calls.append(a))
    try:
        ar._log_agent_completion({
            'project_id': 'p', 'session_id': 'c1', '_notify_session': 'parent-1',
            'incognito': True, 'status': 'completed', 'log_lines': ['secret'],
        })
    except Exception:
        pass
    assert calls == []


def test_notify_fires_once_and_is_latched(monkeypatch):
    """Mode B calls this at the turn boundary AND again at process exit.

    Without the latch a dispatched child would post its result into the
    spawner's chat twice — and the second copy arrives whenever the process
    happens to die, which reads as the agent repeating itself for no reason.
    """
    calls = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda *a, **k: calls.append(a))
    sess = {'project_id': 'p', 'session_id': 'child',
            '_notify_session': 'parent', 'log_lines': ['the answer is 4']}
    ar._maybe_notify_spawner(sess, 'the answer is 4')
    ar._maybe_notify_spawner(sess, 'the answer is 4')
    assert len(calls) == 1
    assert sess['_notify_session_sent'] is True


def test_no_notify_while_waiting_for_question(monkeypatch):
    """Regression, found 2026-09-18 (sessions 7a01a27211ea / e0eb419b1686):
    both stream readers call `_log_agent_completion` UNCONDITIONALLY in their
    exit-cleanup `finally` block, including when the process was killed right
    after an AskUserQuestion tool call (`waiting_for_question=True`, status
    forced to 'idle' so the guardian doesn't race in — see the AskUserQuestion
    branch in _read_agent_stream_b). That kill is a PAUSE, not a finish: the
    child is waiting for its answer and resumes via `-r` once one arrives.

    Before the fix, every such pause fired a genuinely fresh, durably-enqueued
    "[dispatched agent finished]" notification (a fresh `_delegation_turn`, so
    the SQL dedup in mc/delegation_delivery.py — correctly idempotent per
    event_id — had nothing to catch), and a child that asked 2-3 questions
    before truly finishing told its spawner it was "done" 2-3 times over.
    """
    calls = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda *a, **k: calls.append(a))
    sess = {'project_id': 'p', 'session_id': 'child', '_notify_session': 'parent',
            'status': 'idle', 'waiting_for_question': True,
            'log_lines': ['let me check something first']}
    ar._maybe_notify_spawner(sess, 'let me check something first')
    assert calls == []
    assert not sess.get('_notify_session_sent')

    # Once the question is answered, waiting_for_question is cleared (see
    # agent_followup) and a REAL completion must still notify normally.
    sess['waiting_for_question'] = False
    ar._maybe_notify_spawner(sess, 'all done, the answer is 4')
    assert len(calls) == 1


def test_last_reply_text_skips_status_lines_and_the_task_seed():
    """MC-935 in miniature: handing back the task instead of the answer."""
    sess = {'log_lines': [
        '> Ron: run the tests',          # dispatcher's seed
        'all 14 tests passed',           # the real answer
        '[exited with code 0]',          # MC status line
    ]}
    assert ar._last_reply_text(sess) == 'all 14 tests passed'
    assert ar._last_reply_text({'log_lines': ['> Ron: x', '[status]']}) == ''


def test_completion_persists_spawner_onto_the_agent_log_row(monkeypatch, tmp_path):
    """The nesting feature (rail: worker indented under its spawner) needs a
    durable record of who dispatched whom — `_notify_session` lived only on
    the in-memory session dict, so it vanished the moment the child's process
    exited or the server restarted. `_log_agent_completion` is the one place
    that writes the durable agent_log row; the spawner id must land there.
    """
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_notify_agent_spawner', lambda *a, **k: None)
    session = {
        'project_id': 'mission_control', 'session_id': 'child-1',
        '_notify_session': 'parent-1', 'status': 'completed',
        'task': 'run the tests', 'log_lines': ['hello', 'all tests passed'],
    }
    ar._log_agent_completion(session)
    log = ar._load_agent_log('mission_control')
    assert log[0]['spawned_by_session_id'] == 'parent-1'


def test_completion_does_not_persist_a_self_pointing_spawner(monkeypatch, tmp_path):
    """Same self-notify guard as `_maybe_notify_spawner`, applied to the durable
    row: a session naming itself must not render as its own nested child."""
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_notify_agent_spawner', lambda *a, **k: None)
    session = {
        'project_id': 'mission_control', 'session_id': 'self-1',
        '_notify_session': 'self-1', 'status': 'completed',
        'log_lines': ['done'],
    }
    ar._log_agent_completion(session)
    log = ar._load_agent_log('mission_control')
    assert log[0]['spawned_by_session_id'] == ''


def test_ordinary_session_has_no_spawner_field_set(monkeypatch, tmp_path):
    """The overwhelming majority of sessions are user-opened, not dispatched —
    this must stay a silent no-op for them."""
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    session = {
        'project_id': 'mission_control', 'session_id': 'plain-1',
        'status': 'completed', 'log_lines': ['hi'],
    }
    ar._log_agent_completion(session)
    log = ar._load_agent_log('mission_control')
    assert log[0]['spawned_by_session_id'] == ''


def test_callback_names_the_agent_not_its_record(monkeypatch, tmp_path):
    """A live session's `character` is a dict, not a string.

    The first real callback (2026-09-09) opened with the entire character
    record -- scope, engine, avatar, model -- where "Tobin" belonged.
    """
    captured = {}

    from mc.delegation_delivery import DeliveryStore
    monkeypatch.setattr(ar, '_delivery_store', DeliveryStore(tmp_path / 'delivery.db'))

    ar._notify_agent_spawner('p', 'parent', {
        'session_id': 'child',
        'character': {'agent_name': 'Tobin', 'display_name': 'builder',
                      'engine': {'model': 'claude-sonnet-5'}},
        'status': 'completed', 'task': 't',
    }, '4')
    row = ar._delivery_store.status('outbox', 'child:turn:1', 'p')
    assert row is not None
    assert 'Tobin' in row['payload']
    assert 'claude-sonnet-5' not in row['payload']
