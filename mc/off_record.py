"""Off the record: the conversations memory may never ingest.

Two facts about a conversation used to be one flag:

  * its LAUNCH SHAPE: an incognito chat starts with no memory and no rules
    injected (`session['incognito']`, and `incognito: True` on its agent-log
    row so a revive after a restart starts the same way);
  * whether memory may INGEST it: Scribe, the checkpointer, the Distiller,
    mint, the cold search index, the "Recent conversations" prompt block.

Since 2026-12-01 an incognito chat keeps a listing row in the agent log (it
is "off the record, not gone"), and any chat can be taken out of memory with
"Forget this conversation". So the second fact needs its own durable owner,
and that owner is the registry at ~/.clayrune/incognito_sessions.json: every
id of an off-the-record conversation (Clayrune session id, each transcript
id, the provider's own id) is marked there.

Every memory reader asks this module, never the in-memory flag alone. All
answers FAIL CLOSED: an unreadable registry means "off the record", so the
worst outcome of a damaged file is that memory learns too little.
"""

from mc import agent_runtime as _agent_runtime
from mc.core import _log, now_iso

_UNSET = object()

# Fields that name a conversation on an agent-log row or a live session dict.
_ID_FIELDS = ('session_id', 'claude_session_id', 'provider_session_id')
_ID_LIST_FIELDS = ('claude_session_ids', '_claude_transcript_history')


def snapshot():
    """The registry as {id: marked_at}, or None when it cannot be read."""
    return _agent_runtime._load_incognito_registry()


def ids_of(obj) -> list:
    """Every id that names this conversation, in a stable order."""
    out = []
    if not isinstance(obj, dict):
        return out
    for field in _ID_FIELDS:
        value = obj.get(field)
        if isinstance(value, str) and value and value not in out:
            out.append(value)
    for field in _ID_LIST_FIELDS:
        values = obj.get(field)
        for value in values if isinstance(values, (list, tuple)) else ():
            if isinstance(value, str) and value and value not in out:
                out.append(value)
    return out


def is_marked(obj, registry=_UNSET) -> bool:
    """True only on a POSITIVE mark. For display (the badge); never for a
    memory gate, because an unreadable registry answers False here."""
    reg = snapshot() if registry is _UNSET else registry
    if not reg:
        return False
    return any(i in reg for i in ids_of(obj))


def is_off_record(obj, registry=_UNSET) -> bool:
    """The memory gate for a row or a session dict. Fails closed."""
    if isinstance(obj, dict) and obj.get('incognito'):
        return True
    reg = snapshot() if registry is _UNSET else registry
    if reg is None:
        return True
    return any(i in reg for i in ids_of(obj))


def id_off_record(session_id, registry=_UNSET) -> bool:
    """The memory gate for a bare id. Fails closed."""
    reg = snapshot() if registry is _UNSET else registry
    if reg is None:
        return True
    return bool(session_id) and session_id in reg


def on_record(rows, registry=_UNSET) -> list:
    """`rows` without the off-the-record ones. The registry is read once.
    An unreadable registry returns [] (nothing is known to be safe)."""
    reg = snapshot() if registry is _UNSET else registry
    if reg is None:
        return []
    return [r for r in rows or [] if not is_off_record(r, reg)]


def mark(ids) -> None:
    """Durably mark ids. Best-effort, like `mark_transcript_incognito`."""
    for sid in ids or ():
        if isinstance(sid, str) and sid:
            _agent_runtime.mark_transcript_incognito(sid)


def unmark(ids) -> list:
    """Remove marks; returns the ids actually removed. Raises OSError when
    the registry cannot be read or written (the caller must not report a
    conversation as back on the record when it is not)."""
    from mc import incognito_registry
    return incognito_registry.unmark(
        _agent_runtime._incognito_registry_path(), ids)


def note_session_ids(session) -> None:
    """A session learned a new id (a transcript id on INIT or rollover).
    If the conversation is off the record, the new id is too. A normal chat
    that was forgotten and later resumed keeps its marks this way."""
    if not isinstance(session, dict):
        return
    if session.get('incognito') or is_marked(session):
        mark(ids_of(session))


def resume_keeps_incognito(resume_id, rows) -> bool:
    """Whether resuming `resume_id` must start in the incognito launch shape
    even though the caller did not ask for it (a client that lost the flag, a
    restart). `rows` is the project's agent log.

    A row that names the id decides: incognito row -> True; an ordinary row
    -> False (a forgotten normal chat resumes normally, and stays out of
    memory through the registry gates). No row at all: an incognito chat
    from before rows were kept, so a mark alone decides. Fails closed.
    """
    if not resume_id:
        return False
    named = [r for r in rows or [] if isinstance(r, dict) and resume_id in ids_of(r)]
    if any(r.get('incognito') for r in named):
        return True
    if named:
        return False
    return id_off_record(resume_id)


def completion_entry(session, summary, *, model='', history=None, status=None) -> dict:
    """The agent-log row for a finished incognito turn.

    Deliberately small: enough to list, badge, reopen and resume the chat.
    No usage, cost, token telemetry, delegation or delivery fields: those
    belong to paths an incognito session never enters. `scribed` stays False
    and is never set: the registry, not this marker, is what keeps the row
    out of memory, so "Keep on the record" can hand it to the Scribe later.
    """
    csids = list(history or [])
    csid = session.get('claude_session_id') or ''
    if csid and csid not in csids:
        csids.append(csid)
    provider = session.get('provider') or 'claude'
    return {
        'ts': now_iso(),
        'task': session.get('task', ''),
        'status': status or session.get('status', 'unknown'),
        'summary': (summary or '')[:2000],
        'session_id': session.get('session_id', ''),
        'claude_session_id': csid,
        'claude_session_ids': csids,
        'provider_session_id': session.get('provider_session_id') or '',
        'started_at': session.get('started_at', ''),
        'provider': provider,
        'character': session.get('character'),
        'trigger_type': session.get('trigger_type', 'manual'),
        'source': session.get('source', ''),
        'agent_model': model,
        'model': model,
        'pinned_model': session.get('pinned_model') or '',
        'observed_model': session.get('observed_model') or '',
        'incognito': True,
        'scribed': False,
    }


def record_completion(session, summary, update_agent_log, *, model='', history=None,
                      status=None) -> bool:
    """Write (or refresh) the one listing row of an incognito conversation
    and mark every id it has. Never raises.

    The marks are written BEFORE the row: a row that exists without its mark
    would still be skipped (its own `incognito` flag gates it), but the
    transcript it names would not be.
    """
    project_id = session.get('project_id')
    sid = session.get('session_id', '')
    if not project_id or not sid:
        return False
    try:
        entry = completion_entry(session, summary, model=model, history=history,
                                 status=status)
        mark(ids_of(entry))

        def upsert(log):
            for i, row in enumerate(log):
                if isinstance(row, dict) and row.get('session_id') == sid:
                    merged = list(row.get('claude_session_ids') or [])
                    for csid in entry['claude_session_ids']:
                        if csid not in merged:
                            merged.append(csid)
                    entry['claude_session_ids'] = merged
                    entry['started_at'] = row.get('started_at') or entry['started_at']
                    if row.get('human_joined'):
                        entry['human_joined'] = True
                    log.pop(i)
                    break
            log.insert(0, entry)
        update_agent_log(project_id, upsert)
        return True
    except Exception as e:
        _log(f'[off-record] listing row write failed for {sid[:12]}: {e}')
        return False


def set_row_launch_shape(update_agent_log, project_id, ids, incognito) -> int:
    """Flip `incognito` on every row naming one of `ids`. Returns rows changed.
    "Keep on the record" clears it so the next resume is an ordinary chat."""
    wanted = set(ids or ())
    changed = 0

    def flip(log):
        nonlocal changed
        for row in log:
            if isinstance(row, dict) and wanted.intersection(ids_of(row)):
                if bool(row.get('incognito')) != bool(incognito):
                    row['incognito'] = bool(incognito)
                    changed += 1
    update_agent_log(project_id, flip)
    return changed


def annotate(listing, agent_log=None) -> list:
    """Stamp `off_record` on conversation-list rows (in place) for the badge.
    Positive marks only: an unreadable registry badges nothing."""
    reg = snapshot() or {}
    incognito_ids = set()
    for row in agent_log or []:
        if isinstance(row, dict) and row.get('incognito'):
            incognito_ids.update(ids_of(row))
    for item in listing or []:
        if not isinstance(item, dict):
            continue
        ids = [item.get('claude_session_id'), item.get('mc_session_id'),
               item.get('provider_session_id')]
        ids = [i for i in ids if i]
        item['off_record'] = any(i in reg or i in incognito_ids for i in ids)
        item['incognito'] = any(i in incognito_ids for i in ids)
    return listing
