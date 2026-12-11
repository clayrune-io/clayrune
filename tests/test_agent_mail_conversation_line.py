"""The ``Conversation:`` line of an agent email (mc/agent_mail_conversation_line.py)."""

from mc.agent_mail_conversation_line import conversation_label, MAX_CHARS
import pytest
import threading
from types import SimpleNamespace

from mc.delegation_delivery import DeliveryStore
from mc.triggered_turns import MachineTurnLine, UserTurnLine, user_turn_line
from test_agent_mail_outbound import out, kit, setup, env, prepare, request  # noqa: F401


def turn(text, label='Ron'):
    return user_turn_line(label, text)


def test_latest_user_turn_beats_the_first_task():
    s = {'task': 'months old topic', 'log_lines': [turn('months old topic'), 'agent reply',
                                                      turn('now fix the email context line')]}
    assert conversation_label(s, 'sid') == 'now fix the email context line'


def test_queued_label_and_agent_lines_are_ignored():
    s = {'task': 't', 'log_lines': [user_turn_line('[queued] Ron', 'queued follow up question'),
                                    '> Ron: a plain string line is not a user turn marker']}
    assert conversation_label(s, 'sid') == 'queued follow up question'


def test_trivial_latest_turn_falls_back_to_the_previous_real_one():
    s = {'task': 't', 'log_lines': [turn('review the outbound mail change'), 'x', turn('ok')]}
    assert conversation_label(s, 'sid') == 'review the outbound mail change'


def test_markers_and_upload_paths_are_stripped():
    text = ('look at this [Screenshot: C:\\Users\\r\\mc\\data\\uploads\\agent_ab12.png] '
            'and [file:/x/y.txt|Label] also /srv/mc/data/uploads/p.png please')
    assert conversation_label({'log_lines': [turn(text)]}, 'sid') == 'look at this and also please'


def test_truncated_marker_at_end_does_not_leak():
    s = {'task': 'fix it [Screenshot: C:\\Users\\levir\\Documents\\_claude\\mission-control\\data\\upl'}
    assert conversation_label(s, 'sid') == 'fix it'


def test_marker_only_message_falls_through():
    s = {'task': 'real task', 'log_lines': [turn('[Screenshot: /d/uploads/a.png]')]}
    assert conversation_label(s, 'sid') == 'real task'


def test_word_boundary_cut_with_ellipsis():
    text = 'alpha ' * 40
    got = conversation_label({'log_lines': [turn(text)]}, 'sid')
    assert got.endswith('\u2026') and len(got) <= MAX_CHARS + 1
    assert got[:-1].split() == ['alpha'] * len(got[:-1].split())  # no half word


def test_short_text_is_untouched_and_giant_token_hard_cuts():
    assert conversation_label({'task': 'short one'}, 'sid') == 'short one'
    got = conversation_label({'task': 'x' * 500}, 'sid')
    assert got == 'x' * MAX_CHARS + '\u2026'


def test_whitespace_collapsed_and_first_line_of_task_used():
    assert conversation_label({'task': '\n\n  first   line\nsecond line'}, 'sid') == 'first line'


def test_preamble_header_is_stripped():
    s = {'task': '[Now 2026-12-11 15:36 PST]\n\nFrom Dave, small fix'}
    assert conversation_label(s, 'sid') == 'From Dave, small fix'


def test_falls_back_to_session_id_and_never_raises():
    assert conversation_label({}, 'sid-1') == 'sid-1'
    assert conversation_label({'task': None, 'log_lines': None}, 'sid-1') == 'sid-1'
    assert conversation_label({'log_lines': 5}, 'sid-1') == 'sid-1'


def test_mail_body_uses_the_label_and_a_changed_label_cannot_conflict_a_retry(out):
    out.session['log_lines'] = [turn('first topic of the chat')]
    first = prepare(out)
    with out.store._read() as db:
        row = db.execute('SELECT payload FROM mail_outbound_intents').fetchone()
    assert row is not None
    # The chat moves on; the SAME request is retried.
    out.session['log_lines'].append(turn('a different topic entirely'))
    again = prepare(out)
    assert again == first  # same intent, no intent_conflict
    value, _ = out.outbound._payload(_row(out, first['intent_id']))
    assert 'Conversation: first topic of the chat\n' in value['body']
    assert 'different topic' not in value['body']
    # A fresh request (new request_id) is built from the current label.
    second = prepare(out, request_id='note2')
    value2, _ = out.outbound._payload(_row(out, second['intent_id']))
    assert 'Conversation: a different topic entirely\n' in value2['body']


def _row(out, intent_id):
    with out.store._read() as db:
        r = db.execute('SELECT * FROM mail_outbound_intents WHERE intent_id=?', (intent_id,)).fetchone()
    return dict(r)


# --- machine turns are never the label ---------------------------------------

MACHINE_TURNS = {
    'dispatch callback': '[dispatched agent finished] Tobin (session 5bdfdcc225ef) ended with status=idle.',
    'job exit': '[background job finished] job abc123 exited (shell: bash) (exit code 0) after 4.2s.',
    'stop hook': 'Stop hook feedback: BREVITY RULE VIOLATED, re-send the same content compressed.',
    'question answer': 'I answered your AskUserQuestion through the Clayrune UI. The values below are my chosen responses.',
}
HUMAN = 'please review the outbound mail change'


@pytest.mark.parametrize('kind', MACHINE_TURNS)
def test_structural_machine_turn_newest_is_skipped(kind):
    """Delivery code marks its turns MachineTurnLine: no text is consulted."""
    s = {'task': 't', 'log_lines': [turn(HUMAN), 'agent reply',
                                    user_turn_line('Ron', MACHINE_TURNS[kind], machine=True)]}
    assert isinstance(s['log_lines'][-1], MachineTurnLine) and isinstance(s['log_lines'][-1], UserTurnLine)
    assert conversation_label(s, 'sid') == HUMAN


def test_structural_skip_needs_no_known_prefix():
    s = {'task': 't', 'log_lines': [turn(HUMAN), user_turn_line('Ron', 'wording nobody has listed', machine=True)]}
    assert conversation_label(s, 'sid') == HUMAN


@pytest.mark.parametrize('kind', MACHINE_TURNS)
def test_fallback_prefix_catches_plain_user_lines(kind):
    """After a restart or a revive the mark is gone: the prefix list is the net."""
    s = {'task': 't', 'log_lines': [turn(HUMAN), 'agent reply', turn(MACHINE_TURNS[kind])]}
    assert not isinstance(s['log_lines'][-1], MachineTurnLine)
    assert conversation_label(s, 'sid') == HUMAN


def test_scheduled_run_label_is_structural_and_machine_only_falls_to_task():
    s = {'task': 'the real first task', 'log_lines': [user_turn_line('[scheduled run]', 'nightly sweep please')]}
    assert conversation_label(s, 'sid') == 'the real first task'
    s = {'task': 'the real first task', 'log_lines': [turn(MACHINE_TURNS['dispatch callback'], ),
                                                     user_turn_line('Ron', MACHINE_TURNS['job exit'], machine=True)]}
    assert conversation_label(s, 'sid') == 'the real first task'


def test_inbox_wake_marks_the_line_it_appends_and_a_typed_followup_does_not(monkeypatch, tmp_path):
    """Real path: _process_inbox -> agent_followup. The callback line is a
    MachineTurnLine, so the mail label skips it and keeps the human turn."""
    import tempfile
    from flask import Flask
    from mc.blueprints import agent_routes as ar
    ar._delegation_app = Flask('test-conv-line')
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_model_quota_blocked', lambda *a: '')
    monkeypatch.setattr(ar, 'load_project', lambda pid: {'id': pid, 'project_path': tempfile.gettempdir()})
    monkeypatch.setattr(ar, 'get_manager', lambda pid: SimpleNamespace(lock=threading.RLock()))
    monkeypatch.setattr(ar, '_log_agent_activity', lambda *a: None)

    class Runtime:
        def write_followup(self, handle, message):
            handle.session_dict['provider_session_id'] = 'thread'
    monkeypatch.setattr(ar._agent_runtime, 'get_runtime', lambda provider: Runtime())
    store = DeliveryStore(tmp_path / 'delivery.db')
    monkeypatch.setattr(ar, '_delivery_store', store)
    msg = '[dispatched agent finished] Tobin (session abc) ended with status=idle.'
    body = {'event_id': 'kid:turn:1', 'child_session_id': 'kid', 'who': 'w', 'status': 'completed',
            'task': 't', 'summary': 's', 'provider': 'codex', 'model': 'm', 'message': msg}
    store.enqueue('kid:turn:1', 'p', 'parent', body)
    store.accept('kid:turn:1', 'p', 'parent', body)
    row = store.claim_inbox()
    assert row
    parent = {'project_id': 'p', 'status': 'completed', 'mode': 'A', 'provider': 'codex',
              'agent_model': 'gpt-5.6-luna', 'incognito': False, 'session_id': 'parent',
              'task': 'old first task', 'log_lines': [turn(HUMAN), 'agent reply']}
    monkeypatch.setattr(ar, 'agent_sessions', {'parent': parent})
    ar._process_inbox(row)
    appended = [l for l in parent['log_lines'] if isinstance(l, UserTurnLine) and msg in l]
    assert len(appended) == 1 and isinstance(appended[0], MachineTurnLine)
    assert conversation_label(parent, 'parent') == HUMAN
