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

A MISSING registry is not unreadable: a fresh install has none, so it cannot
mean "everything is off the record". That leaves one hole (the file is
deleted, or a backup is restored over a machine that never had it), and it
is closed by a second durable owner: every off-the-record agent-log row
carries its own marker (`incognito: True` for an incognito chat,
`off_record: True` for a forgotten one), and every gate here ORs the row's
marker with the registry. The registry is rebuilt from those rows and from
the forget records at startup and after a restore (mc/off_record_repair.py).
It never shrinks except through "Keep on the record" / "Undo forget".
"""

from pathlib import Path

from mc import agent_runtime as _agent_runtime
from mc.core import _log, now_iso

_UNSET = object()

# Fields that name a conversation on an agent-log row or a live session dict.
_ID_FIELDS = ('session_id', 'claude_session_id', 'provider_session_id')
_ID_LIST_FIELDS = ('claude_session_ids', '_claude_transcript_history')

# The marker a forgotten conversation's agent-log rows (and its live session
# dict) carry. An incognito row carries `incognito: True` instead; both count.
ROW_MARKER = 'off_record'

# What an agent caller may see of an off-the-record row (`agent_view`): ids,
# status and timing only. A whitelist, so a text field added to rows later
# is withheld by default.
_AGENT_VISIBLE_FIELDS = (
    'ts', 'status', 'session_id', 'claude_session_id', 'claude_session_ids',
    'provider_session_id', 'started_at', 'provider', 'trigger_type',
    'incognito', ROW_MARKER, 'ts_relative', 'started_relative')


def registry_path() -> Path:
    """Where the registry lives (backups copy it; a restore merges into it)."""
    return _agent_runtime._incognito_registry_path()


def has_own_marker(obj) -> bool:
    """True when the row/session says so itself, whatever the registry says."""
    return isinstance(obj, dict) and bool(obj.get('incognito') or obj.get(ROW_MARKER))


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
    """The memory gate for a row or a session dict. Fails closed.

    The row's own marker is checked first, so a marked row stays off the
    record when the registry file is missing."""
    if has_own_marker(obj):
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


def _signal_ids(signal) -> list:
    more = signal.get('csids')
    named = [signal.get('sid'), signal.get('csid')]
    named.extend(more if isinstance(more, (list, tuple)) else ())
    return [i for i in named if isinstance(i, str) and i]


def signal_off_record(signal, registry=_UNSET) -> bool:
    """The memory gate for one Distiller signal: `sid` is the Clayrune session
    it came from, `csid` the transcript, `csids` every other id of that
    session (signals stored before 2026-12-01 carry `sid` only until a server
    start stamps them, mc/conversation_forget_signals.py). Fails closed."""
    reg = snapshot() if registry is _UNSET else registry
    if reg is None or not isinstance(signal, dict):
        return True
    return any(i in reg for i in _signal_ids(signal))


def on_record_signals(signals, registry=_UNSET) -> list:
    """`signals` without the off-the-record ones. The registry is read once;
    an unreadable one returns [] (nothing is known to be safe)."""
    reg = snapshot() if registry is _UNSET else registry
    if reg is None:
        return []
    return [s for s in signals or [] if not signal_off_record(s, reg)]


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


def note_session_ids(session, load_rows=None) -> None:
    """A session learned a new id (a transcript id on INIT or rollover).
    If the conversation is off the record, the new id is too. A normal chat
    that was forgotten and later resumed keeps its marks this way.

    `load_rows(project_id)` returns the project's agent log. It is the second
    owner: when the registry has no mark for this session (it is unreadable,
    missing, or lost the mark), a marked row that shares an id decides. With
    the registry unreadable AND no rows to ask, the id is marked: nothing
    says the conversation is safe to ingest.
    """
    if not isinstance(session, dict):
        return
    ids = ids_of(session)
    off = has_own_marker(session)
    if not off:
        reg = snapshot()
        off = bool(reg) and any(i in reg for i in ids)
        if not off and load_rows is not None:
            try:
                wanted = set(ids)
                off = any(has_own_marker(r) and wanted.intersection(ids_of(r))
                          for r in load_rows(session.get('project_id')) or [])
            except Exception as e:
                _log(f'[off-record] agent log unreadable while noting a session id: {e}')
                off = reg is None
        elif not off and reg is None:
            off = True
    if off:
        if not session.get('incognito'):
            session[ROW_MARKER] = True
        mark(ids)


def heal_from_rows(resume_id, rows) -> bool:
    """A chat is being resumed: when a marked row names `resume_id`, put every
    id of that row (and the resume id) back in the registry. This is what
    keeps a forgotten chat out of memory when it is resumed after the
    registry file went missing. Returns whether its rows mark it."""
    if not resume_id:
        return False
    found = False
    for row in rows or []:
        if has_own_marker(row) and resume_id in ids_of(row):
            found = True
            mark(ids_of(row))
    return found


def stamp_row(entry, session, log) -> bool:
    """A completion row is about to be written (call it under the agent-log
    lock, with the log in hand). When the conversation is off the record
    (the session says so, the registry holds one of its ids, or an earlier
    row of the same conversation carries the marker) the new row gets the
    marker too, the session dict gets it, and every id is marked. Positive
    marks only: an unreadable registry stamps nothing, because a stamp is
    permanent and the gates already fail closed while it is unreadable.
    Never raises."""
    try:
        ids = ids_of(entry)
        for i in ids_of(session):
            if i not in ids:
                ids.append(i)
        off = isinstance(session, dict) and bool(session.get(ROW_MARKER))
        if not off:
            reg = snapshot()
            off = bool(reg) and any(i in reg for i in ids)
        if not off:
            wanted = set(ids)
            off = any(isinstance(r, dict) and r.get(ROW_MARKER)
                      and wanted.intersection(ids_of(r)) for r in log or [])
        if not off:
            return False
        entry[ROW_MARKER] = True
        if isinstance(session, dict):
            session[ROW_MARKER] = True
        mark(ids)
        return True
    except Exception as e:
        _log(f'[off-record] could not stamp a completion row: {e}')
        return False


def set_row_marker(update_agent_log, project_id, ids, value) -> list:
    """Set or clear the forgotten-row marker on every row naming one of
    `ids`. Returns the session ids of the rows changed."""
    wanted = set(ids or ())
    changed = []

    def flip(log):
        for row in log:
            if isinstance(row, dict) and wanted.intersection(ids_of(row)):
                if bool(row.get(ROW_MARKER)) != bool(value):
                    if value:
                        row[ROW_MARKER] = True
                    else:
                        row.pop(ROW_MARKER, None)
                    changed.append(row.get('session_id', ''))
    update_agent_log(project_id, flip)
    return changed


def marked_row_ids(rows) -> list:
    """Every id named by a row that carries its own marker."""
    out = []
    for row in rows or []:
        if has_own_marker(row):
            for i in ids_of(row):
                if i not in out:
                    out.append(i)
    return out


def transcript_owner_ids(path) -> list:
    """The ids that decide whether a transcript FILE is off the record: its
    own stem, and for a subagent transcript the conversation it belongs to.

    A Task-tool or Workflow subagent writes `<parent>/subagents/agent-<id>.jsonl`
    (nested deeper for a workflow). Its stem is never in the registry, so the
    directory above `subagents`, which is named after the parent transcript,
    decides too.
    """
    p = Path(path)
    ids = [p.stem] if p.stem else []
    parts = p.parts
    for i, part in enumerate(parts[:-1]):
        if part == 'subagents' and i > 0 and parts[i - 1] not in ids:
            ids.append(parts[i - 1])
    return ids


def path_off_record(path, registry=_UNSET) -> bool:
    """The memory gate for a transcript file. Fails closed.

    Without a registry in hand it asks `is_transcript_incognito` per owner
    id, the one question every transcript reader in agent_runtime already
    asks (tests/test_memory_fts.py pins that seam for the indexer)."""
    owners = transcript_owner_ids(path)
    if registry is _UNSET:
        return any(_agent_runtime.is_transcript_incognito(i) for i in owners)
    if registry is None:
        return True
    return any(i in registry for i in owners)


class Recheck:
    """The gate asked a second time, immediately before a memory write.

    A model call (Scribe, the checkpointer) sits between a writer's first
    gate and its write and can take minutes. A Forget that lands in that
    window has already cleaned the files; without this the writer would put
    the conversation straight back. The writer passes this object to
    `_commit_managed_entry`, which calls it under the memory write lock (the
    lock Forget's own edits take), and then reads `.refused`."""

    def __init__(self, obj):
        self.obj = obj
        self.refused = False

    def __call__(self) -> bool:
        self.refused = is_off_record(self.obj)
        return self.refused


def agent_view(rows, registry=_UNSET) -> list:
    """Agent-log rows as an AGENT caller may read them: an off-the-record
    row keeps its ids, status and timing and loses its task and reply text
    (and every other field). The human dashboard gets the rows whole. An
    unreadable registry redacts every row (fails closed)."""
    reg = snapshot() if registry is _UNSET else registry
    out = []
    for row in rows or []:
        if isinstance(row, dict) and is_off_record(row, reg):
            slim = {k: row[k] for k in _AGENT_VISIBLE_FIELDS if k in row}
            slim.update({'task': '', 'summary': '', ROW_MARKER: True, 'redacted': True})
            out.append(slim)
        else:
            out.append(row)
    return out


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


def agent_listing(listing, agent_log=None) -> list:
    """The conversation list as an AGENT caller may read it: without the
    off-the-record chats (the rows carry the chat's first and last messages).
    An unreadable registry lists nothing (fails closed)."""
    reg = snapshot()
    if reg is None:
        return []
    marked = set(marked_row_ids(agent_log))
    out = []
    for item in listing or []:
        if not isinstance(item, dict):
            continue
        ids = [item.get('claude_session_id'), item.get('mc_session_id'),
               item.get('provider_session_id'), item.get('session_id')]
        if item.get('incognito') or any(i and (i in reg or i in marked) for i in ids):
            continue
        out.append(item)
    return out


def annotate(listing, agent_log=None) -> list:
    """Stamp `off_record` on conversation-list rows (in place) for the badge.
    Positive marks only: an unreadable registry badges nothing."""
    reg = snapshot() or {}
    incognito_ids, marked_ids = set(), set()
    for row in agent_log or []:
        if isinstance(row, dict) and row.get('incognito'):
            incognito_ids.update(ids_of(row))
        if has_own_marker(row):
            marked_ids.update(ids_of(row))
    for item in listing or []:
        if not isinstance(item, dict):
            continue
        ids = [item.get('claude_session_id'), item.get('mc_session_id'),
               item.get('provider_session_id')]
        ids = [i for i in ids if i]
        item['off_record'] = any(i in reg or i in marked_ids for i in ids)
        item['incognito'] = any(i in incognito_ids for i in ids)
    return listing
