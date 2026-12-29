"""Claude's safeguard can move a chat to another model, or stop it.

Claude Code reports it on stream-json and in the transcript (measured on
2.1.352 and 2.1.353; the transcript uses camelCase names for the same fields):

- `system/model_refusal_fallback`: the safeguard of `original_model` declined,
  `fallback_model` answers instead. With scope `session` every later turn of
  that process stays on the fallback model too. `retracted_message_uuids` are
  the messages of the declined attempt, which the CLI takes back. The first
  answer after it can name the same ones in `supersedes`.
- `system/model_refusal_no_fallback`: declined, and no second model answers.
  Its `content` is empty, and it can repeat many times for one user message.
  Each one is followed by an assistant message of the CLI itself that says the
  same in three paragraphs (model `<synthetic>`, `is_api_error_message`,
  `refused_message_id`). The chat gets one line for it all: ours.

The state lives in `session['model_fallback']` = {from, to, category, rechosen}
for as long as the process answers from `to`. `session['model']` stays what was
REQUESTED: the next process is launched with it, and a launch on the original
model answers from the original model again (measured with -r).
"""
import json
import re
import time

from mc import agent_log_version

KEY = 'model_fallback'
_SENT = '_refusal_sent'            # [(message uuid, [visible lines], [raw texts])]
_SENT_MAX = 200
_TAKEN = '_refusal_taken_back'     # [(one-based line position, text)] for open streams
_NO_FALLBACK_SEEN = '_refusal_no_fallback_seen'
_HIDE = '_refusal_hide'            # the reader is on the CLI's copy of a stop already shown
_STOPPED = '_refusal_stopped'      # the line that stands in for this turn's reply
# A taken-back line is blanked, not deleted: the SSE cursor counts lines.
TAKEN_BACK = ''


def model_label(model):
    """'claude-opus-5-5' -> 'Opus 5.5'. Any other shape is returned unchanged."""
    model = str(model or '')
    m = re.fullmatch(r'claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?(?:\[\w+\])?', model)
    if not m:
        return model
    return m.group(1).capitalize() + ' ' + m.group(2) + (f'.{m.group(3)}' if m.group(3) else '')


def parse(msg):
    """The refusal event as {kind, from, to, category, scope, retracted,
    user_message}, or None for any other message."""
    if not isinstance(msg, dict) or msg.get('type') != 'system':
        return None
    kind = {'model_refusal_fallback': 'fallback',
            'model_refusal_no_fallback': 'no_fallback'}.get(msg.get('subtype') or '')
    if not kind:
        return None

    def field(snake, camel):
        return msg.get(snake) if msg.get(snake) is not None else msg.get(camel)
    retracted = field('retracted_message_uuids', 'retractedMessageUuids')
    return {
        'kind': kind,
        'from': str(field('original_model', 'originalModel') or ''),
        'to': str(field('fallback_model', 'fallbackModel') or ''),
        'category': str(field('api_refusal_category', 'apiRefusalCategory') or ''),
        'scope': str(msg.get('scope') or ''),
        'retracted': [u for u in retracted if isinstance(u, str)] if isinstance(retracted, list) else [],
        'user_message': str(field('refused_user_message_uuid', 'refusedUserMessageUuid') or ''),
    }


def is_cli_copy(msg):
    """True for the CLI's own assistant message about a stopped answer."""
    return (isinstance(msg, dict) and msg.get('type') == 'assistant'
            and bool(msg.get('is_api_error_message') or msg.get('isApiErrorMessage'))
            and bool(msg.get('refused_message_id') or msg.get('refusedMessageId'))
            and (msg.get('message') or {}).get('model') == '<synthetic>')


def notice(info):
    """The one chat line: both names and the reason."""
    who = model_label(info.get('from')) or 'the model'
    why = f" (category: {info['category']})" if info.get('category') else ''
    if info.get('kind') == 'no_fallback':
        return (f"[Claude's safeguard stopped {who}{why}. No other model took over. "
                f"Rephrase the message, or choose another model.]")
    to = model_label(info.get('to')) or 'another model'
    if info.get('scope') == 'session':
        return (f"[Claude's safeguard moved this chat from {who} to {to}{why}. "
                f"{to} answers until you choose a model again.]")
    return f"[Claude's safeguard moved this answer from {who} to {to}{why}.]"


def remember(session, msg, visible, raw):
    """Keep which chat lines one streamed message produced, so a later event
    can take them back. Main conversation only: a helper is never retracted
    from this chat."""
    uid = msg.get('uuid')
    if not uid or msg.get('parent_tool_use_id') or not (visible or raw):
        return
    sent = session.setdefault(_SENT, [])
    sent.append((uid, visible, raw))
    del sent[:-_SENT_MAX]


def _positions(items, gone):
    """Where list items ARE one of `gone`. Identity, not equality: a repeated
    identical line from another message stays."""
    ids = {id(x) for x in gone}
    return [i for i, x in enumerate(items) if id(x) in ids]


def take_back(session, uuids):
    """Remove the text of these messages from the chat and from the buffer the
    turn's end scans for question cards. Tool lines stay: the tool may have run.
    Returns the number of chat lines removed."""
    uuids = set(uuids or ())
    sent = session.get(_SENT) or []
    hit = [s for s in sent if s[0] in uuids]
    if not hit:
        return 0
    session[_SENT] = [s for s in sent if s[0] not in uuids]
    with agent_log_version.lock:
        lines = session.get('log_lines') or []
        gone = _positions(lines, [x for s in hit for x in s[1]])
        retractions = [(i + 1, lines[i]) for i in gone]
        for i in gone:
            lines[i] = TAKEN_BACK
        if retractions:
            session.setdefault(_TAKEN, []).extend(retractions)
    buf = session.get('_mc_turn_buf') or []
    for i in _positions(buf, [x for s in hit for x in s[2]]):
        buf[i] = TAKEN_BACK
    return len(gone)


def taken_back_count(session):
    return len(session.get(_TAKEN) or ())


def taken_back_since(session, seen, through, sent):
    """Texts a stream already delivered (position <= `sent`) that were taken
    back after its first `seen` records, so an open chat drops them at once
    instead of at the next status poll."""
    return [text for pos, text in (session.get(_TAKEN) or [])[seen:through] if pos <= sent]


def history_notice(raw_line, messages):
    """The same event read back from a transcript, as a `notice` message. The
    CLI does not keep the messages it took back in the file (checked on a real
    2.1.299 transcript), so there is nothing to remove here. True when the line
    was a refusal event."""
    if 'model_refusal_' not in raw_line:
        return False
    try:
        rec = json.loads(raw_line)
    except ValueError:
        return False
    info = parse(rec)
    if not info or rec.get('isSidechain'):
        return False
    text = notice(info)
    entry = {'role': 'notice', 'text': text, 'timestamp': rec.get('timestamp', '')}
    if info['kind'] == 'no_fallback':
        entry['stopped'] = info['user_message'] or 'unknown'
        told = any(m.get('stopped') == entry['stopped'] and m.get('text') == text
                   for m in _this_turn(messages))
    else:
        last = messages[-1] if messages else {}
        told = last.get('role') == 'notice' and last.get('text') == text
    if not told:
        messages.append(entry)
    return True


def _this_turn(messages):
    """The entries after the last user turn."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get('role') == 'user':
            return messages[i + 1:]
    return messages


def history_cli_copy(rec, messages):
    """True when this transcript record is the CLI's own message about a stop
    the turn already has a line for, so the reader leaves it out."""
    return is_cli_copy(rec) and any(m.get('stopped') for m in _this_turn(messages))


def observe(session, msg):
    """Apply one stream message. True when it was a refusal event, which the
    reader has then finished with."""
    mtype = msg.get('type')
    if mtype == 'assistant':
        if isinstance(msg.get('supersedes'), list) and not msg.get('parent_tool_use_id'):
            take_back(session, [u for u in msg['supersedes'] if isinstance(u, str)])
        if not msg.get('parent_tool_use_id'):
            _note_answer(session, msg)
        return False
    if mtype == 'result':
        session.pop(_SENT, None)
        session.pop(_NO_FALLBACK_SEEN, None)
        return False
    if mtype != 'system':
        return False
    if msg.get('subtype') == 'init':
        state = session.get(KEY)
        if state and msg.get('model') and msg['model'] != state['to']:
            session.pop(KEY, None)     # a new process, back on the asked-for model
        session.pop(_STOPPED, None)    # every turn opens with an init
        return False
    info = parse(msg)
    if not info:
        return False
    now = time.time()
    session['last_output_time'] = now
    if info['kind'] == 'no_fallback':
        key = (info['from'], info['category'], info['user_message'])
        if session.get(_NO_FALLBACK_SEEN) != key:
            session[_NO_FALLBACK_SEEN] = key
            session['log_lines'].append(notice(info))
        session[_STOPPED] = notice(info)
        return True
    take_back(session, info['retracted'])
    if info['to'] and info['scope'] == 'session':
        session[KEY] = {'from': info['from'], 'to': info['to'],
                        'category': info['category'], 'rechosen': False}
    session['log_lines'].append(notice(info))
    return True


def _note_answer(session, msg):
    session.pop(_HIDE, None)
    if not is_cli_copy(msg):
        session.pop(_STOPPED, None)    # the model went on after all
    elif session.get(_STOPPED):
        session[_HIDE] = True


def hides(session, msg):
    """True while the reader is on the CLI's copy of a stop the chat already
    shows. The text still counts as the turn's output (a stopped turn is not an
    empty one); only the chat line is left out."""
    return bool(session.get(_HIDE)) and is_cli_copy(msg)


def new_process(session):
    """A reader starts on a process of its own. The stop of the turn before is
    not its reply: a resume that dies on arrival sends no init to clear it."""
    session.pop(_STOPPED, None)


def stopped_reply(session):
    """What a spawner or a workflow gets as the reply of a turn that ended on a
    stop, else ''. Without it they would get text from before the stop."""
    return session.get(_STOPPED) or ''


def note_choice(session):
    """The user chose a model for this chat: from now on the choice counts
    against the model that really answers, also when it is the first one."""
    if session.get(KEY):
        session[KEY]['rechosen'] = True


def answering_model(session):
    """The model that answers now when it is not the requested one, else ''."""
    state = session.get(KEY)
    return (state or {}).get('to') or ''


def route(session, current, pinned):
    """(current, pinned) for the follow-up's respawn check. Until the user
    chooses again, an old pin must not undo the safeguard's move on its own."""
    state = session.get(KEY)
    if not state:
        return current, pinned
    if state.get('rechosen'):
        return state['to'], pinned
    return current, (current if pinned else pinned)


def view(session):
    """What /agent/status shows, or None."""
    state = session.get(KEY)
    if not state:
        return None
    return {'from': state['from'], 'to': state['to'], 'category': state['category'],
            'from_label': model_label(state['from']), 'to_label': model_label(state['to']),
            'rechosen': bool(state.get('rechosen'))}
