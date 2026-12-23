"""Claude Code's `system/informational` messages as chat lines.

Shape, on stream-json and in the transcript alike (measured on 2.1.352/353):

    {"type": "system", "subtype": "informational", "level": "notice",
     "content": "<text>", "uuid": ..., "tag": <only on some>}

The Agent SDK asks a host to show `content` as plain text at the given level.
Levels `notice` and `warning` get one line each here; anything lower (`info`,
`suggestion`, no level) stays out of the chat.

A hook's `systemMessage` arrives the same way, at `notice`, each line starting
"<event> says: " (measured on 2.1.357). Plugins use it to address the agent, on
the first prompt of every session, so those stay out of the chat too. A
`warning` is always shown.

Some carry a `tag` (`hook_no_verdict`, `settings_not_in_effect`). Nothing on
this branch handles them specially, so they get the same plain line. Code that
does must run BEFORE `observe` in the live readers and finish the message there,
or it would be shown twice.
"""
import json
import re
import time

LEVELS = ('notice', 'warning')
# "UserPromptSubmit says: ", "PreToolUse:Bash says: "
_HOOK_SAYS = re.compile(
    r'(?:SessionStart|SessionEnd|UserPromptSubmit|PreToolUse|PostToolUse|PostToolUseFailure'
    r'|PermissionRequest|Notification|SubagentStart|SubagentStop|Stop|PreCompact|PostCompact)'
    r'(?::\S+)? says:')


def is_informational(msg):
    return (isinstance(msg, dict) and msg.get('type') == 'system'
            and msg.get('subtype') == 'informational')


def plain_line(msg):
    """The one chat line for a notice or warning, else ''.

    One bracket expression on one line: the chat draws that as a status line
    and the reply collector does not take it for the model's text
    (mc/reply_line_kind.py). Brackets inside would break both, so they turn
    into parentheses."""
    if not is_informational(msg) or msg.get('level') not in LEVELS:
        return ''
    content = msg.get('content')
    text = ' '.join(content.split()) if isinstance(content, str) else ''
    if not text or (msg['level'] == 'notice' and _HOOK_SAYS.match(text)):
        return ''
    text = text.replace('[', '(').replace(']', ')')
    return f'[Warning: {text}]' if msg['level'] == 'warning' else f'[{text}]'


def observe(session, msg):
    """Live readers: show a notice or warning. True when the message was an
    informational one, which the reader has then finished with."""
    if not is_informational(msg):
        return False
    line = plain_line(msg)
    if line and not msg.get('parent_tool_use_id'):
        session['last_output_time'] = time.time()
        session['log_lines'].append(line)
    return True


def history_notice(raw_line, messages):
    """The same messages read back from a transcript, as `notice` entries. True
    when the record was an informational message."""
    if '"informational"' not in raw_line:
        return False
    try:
        rec = json.loads(raw_line)
    except ValueError:
        return False
    if not is_informational(rec):
        return False
    line = plain_line(rec)
    if line and not rec.get('isSidechain'):
        messages.append({'role': 'notice', 'text': line,
                         'timestamp': rec.get('timestamp', '')})
    return True
