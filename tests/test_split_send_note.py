from mc import split_send_note
from mc.agent_runtime import strip_injected_preamble


def test_moved_chat_is_titled_by_the_users_message():
    task = 'Fix the menu.\n\nIt will not shrink.'
    turn = split_send_note.render('b3967c78a6b1', 'Older work\n\nwith a gap', task)
    assert strip_injected_preamble(turn) == task
    assert strip_injected_preamble(f'[Now 2026-12-29 18:40 PST]\n\n{turn}') == task


def test_parent_task_cannot_imitate_the_message_line():
    inner = split_send_note.render('aaa', 'first job', 'second job')
    assert split_send_note.strip_leading(split_send_note.render('bbb', inner, 'third job')) == 'third job'


def test_message_quoting_the_line_and_ordinary_text_are_kept():
    task = 'Why does it say\n\nMessage from the user:\nhere?'
    assert split_send_note.strip_leading(split_send_note.render('aaa', '', task)) == task
    for text in ('Moved from chat to email', 'Moved from chat aaa in this project. That chat was working on:\nx'):
        assert split_send_note.strip_leading(text) == text
