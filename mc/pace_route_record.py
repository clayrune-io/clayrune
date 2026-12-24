"""MC-1071: the saved record of a pace reroute, and the Floor line made from it.

``mc/engine_pace_dispatch.py`` decides a reroute; this module only remembers it.
The record lives on the session and on its agent-log row under ``KEY``::

    {'from': 'global:builder', 'from_name': 'Tobin',
     'to': 'global:alt', 'to_name': 'Sol_Tobin', 'reason': '...'}

It belongs to a chat only while that chat is run by the agent it was moved to
(``to``). Rows are found by the Clayrune session id or the vendor's own
conversation id, so a revived or resumed chat finds its record again.
Incognito chats never carry or save one. Nothing here raises: a missing label
must never break a dispatch, a log write or the Floor.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from mc.core import _log

KEY = 'pace_route'
# Which ids were last looked up on a live session, so the Floor's 30s poll
# does not reread the agent log for a chat that was never rerouted.
_CHECKED = '_pace_route_checked'


def _ref(character: Any) -> str:
    if not isinstance(character, Mapping):
        return ''
    scope, name = character.get('scope'), character.get('name')
    return f'{scope}:{name}' if scope and name else ''


def _display(meta: Any, ref: str) -> str:
    meta = meta if isinstance(meta, Mapping) else {}
    return str(meta.get('agent_name') or meta.get('display_name')
               or meta.get('name') or ref.partition(':')[2] or ref).strip()


def _valid(record: Any, session: Mapping) -> dict | None:
    if not isinstance(record, Mapping):
        return None
    if not all(isinstance(record.get(k), str) and record[k] for k in ('from', 'to', 'reason')):
        return None
    if record['to'] != _ref(session.get('character')):
        return None
    return dict(record)


def _native_ids(row: Mapping) -> set[str]:
    ids = {row.get('claude_session_id'), row.get('_resume_id'), row.get('provider_session_id')}
    history = row.get('claude_session_ids')
    if isinstance(history, list):
        ids.update(history)
    return {i for i in ids if isinstance(i, str) and i}


def find(session: Mapping, rows: list | None = None) -> dict | None:
    """The record for this chat: its own, else one saved for the same conversation."""
    if session.get('incognito'):
        return None
    own = _valid(session.get(KEY), session)
    if own or not rows:
        return own
    sid, native = session.get('session_id'), _native_ids(session)
    for row in rows:
        if not isinstance(row, Mapping) or row.get('incognito'):
            continue
        if (sid and row.get('session_id') == sid) or (native & _native_ids(row)):
            record = _valid(row.get(KEY), session)
            if record:
                return record
    return None


def carry_to_row(entry: dict, session: dict, rows: list) -> None:
    """Copy the chat's record onto a row being written. Call before old rows are dropped."""
    try:
        record = find(session, rows)
        if record:
            entry[KEY] = dict(record)
            session[KEY] = record
    except Exception as e:
        _log(f'[pace-route] saving the record failed: {e}', flush=True)


def attach(session: dict | None, pace: Mapping, *, load_project: Callable,
           resolve_character: Callable, update_agent_log: Callable) -> None:
    """Record a reroute on the session just dispatched, and on its saved row.

    ``pace`` is what ``engine_pace_dispatch.prepare`` returned (empty when
    nothing was rerouted). The session's character is the agent it went to.
    """
    if not pace or not session or session.get('incognito') or session.get('housekeeping'):
        return
    try:
        project_id = session.get('project_id')
        to_meta = session.get('character')
        source, target = str(pace.get('rerouted_from') or ''), _ref(to_meta)
        reason = str(pace.get('reroute_reason') or '')
        if not (project_id and source and target and reason):
            return
        project = load_project(project_id) or {}
        from_meta, _ = resolve_character(project.get('project_path', ''), source, project=project)
        record = {'from': source, 'from_name': _display(from_meta, source),
                  'to': target, 'to_name': _display(to_meta, target), 'reason': reason}
        session[KEY] = record

        def save(rows):
            for row in rows:
                if row.get('session_id') == session.get('session_id'):
                    row[KEY] = dict(record)

        update_agent_log(project_id, save)
    except Exception as e:
        _log(f'[pace-route] recording the reroute failed: {e}', flush=True)


def line(record: Mapping) -> str:
    reason = str(record['reason'])
    asked = record.get('from_name') or record['from']
    took = record.get('to_name') or record['to']
    return f'Asked for {asked}, moved to {took}: {reason[:1].upper()}{reason[1:]}'


def _saved_rows(project_id: str) -> list:
    from mc.blueprints.agent_routes import _load_agent_log
    return _load_agent_log(project_id, strict=True)


def figure_fields(session: dict) -> dict:
    """``{KEY: {...}}`` for the Floor figure payload, or ``{}`` when not rerouted."""
    try:
        if session.get('incognito') or not _ref(session.get('character')):
            return {}
        record = find(session)
        if not record and session.get('project_id'):
            # A revived or resumed chat is a new session dict: read it back once.
            checked = '|'.join(sorted(_native_ids(session) | {str(session.get('session_id') or '')}))
            if session.get(_CHECKED) != checked:
                record = find(session, _saved_rows(session['project_id']))
                session[_CHECKED] = checked
                if record:
                    session[KEY] = record
        if not record:
            return {}
        return {KEY: {'asked_for': record.get('from_name') or record['from'],
                      'moved_to': record.get('to_name') or record['to'],
                      'reason': record['reason'], 'line': line(record)}}
    except Exception as e:
        _log(f"[pace-route] Floor line failed for {session.get('session_id')}: {e}", flush=True)
        return {}
