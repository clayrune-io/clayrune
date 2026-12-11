"""The ``Conversation:`` line of an agent email (mc/agent_mail_conversation_line.py)."""

from mc.agent_mail_conversation_line import conversation_label, MAX_CHARS
from mc.triggered_turns import user_turn_line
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
