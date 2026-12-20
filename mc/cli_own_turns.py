"""User-role turns that Claude Code wrote itself, not the person in the chat.

Claude Code records them in the transcript as `type: "user"` with
`isMeta: true`: the size note of an attached image, the text of a loaded skill,
"Your response above was cut off ...", a message from another Claude session, a
wake-up the agent had set. Read as ordinary user turns they came back after a
reload as "> <name>: ..." and went into the next session's handoff as "User: ...".

Two kinds START a turn, so dropping them would leave an answer with no visible
cause. They become one neutral status line (`notice` role):
  * a wake-up the agent set for itself: `wakeupSource` is set;
  * a message from another Claude session: `origin.kind` is "peer".
Every other kind is left out.

Stop-hook feedback is also `isMeta`; it keeps its own marker. Turns that begin
with an injected block (<system-reminder>, <task-notification>) are not claimed
here: the readers already strip or drop those.
"""
_EXCERPT = 160


def _text(rec):
    content = (rec.get('message') or {}).get('content', '')
    if isinstance(content, list):
        content = ' '.join(str(b.get('text', '')) for b in content
                           if isinstance(b, dict) and b.get('type') == 'text')
    return str(content or '').strip()


def is_own_turn(rec):
    """True when the transcript record `rec` is a user-role turn Claude Code
    wrote itself and no other reader rule covers."""
    if not isinstance(rec, dict) or rec.get('type') != 'user' or rec.get('isMeta') is not True:
        return False
    from mc import agent_runtime as art  # it imports this module
    return not art.is_stop_hook_feedback(rec) and not art.is_nonuser_message(_text(rec))


def _one_line(head, text):
    # One bracket expression on one line: the chat draws that as a status line
    # (mc/reply_line_kind.py), and brackets inside would break it.
    text = ' '.join(str(text or '').split()).replace('[', '(').replace(']', ')')
    if len(text) > _EXCERPT:
        text = text[:_EXCERPT].rstrip() + '...'
    return f'[{head}: {text}]' if text else f'[{head}]'


def cause_line(rec):
    """The neutral line for an own turn that started work, else ''."""
    if rec.get('wakeupSource'):
        return _one_line('The agent woke itself up', _text(rec))
    origin = rec.get('origin')
    if isinstance(origin, dict) and origin.get('kind') == 'peer':
        return _one_line('Message from another Claude session', origin.get('body'))
    return ''
