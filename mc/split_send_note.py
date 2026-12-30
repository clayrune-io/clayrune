"""Writer and reader for the context note that opens a moved chat."""

import re

_ASK = '\n\nMessage from the user:\n'
_START = re.compile(r'\s*Moved from chat [\w-]+ in this project\. That chat was working on:\n')


def render(parent: str, parent_task: str, message: str) -> str:
    # A chat title is read back from this turn, so the parent's task must not
    # be able to imitate the line that introduces the user's own message.
    quoted = parent_task.replace('\r\n', '\n').replace(_ASK, '\nMessage from the user:\n')
    return f'Moved from chat {parent} in this project. That chat was working on:\n{quoted}{_ASK}{message}'


def strip_leading(text: str) -> str:
    """The user's own message, or `text` unchanged when no note leads it."""
    start = _START.match(text)
    ask = text.find(_ASK, start.end()) if start else -1
    return text if ask < 0 else text[ask + len(_ASK):]
