"""Move one chat to another vendor, same chat, on a person's click.

A pick ({provider, model}) is stored on the session and its agent-log row and
applies on the person's next message, like the model pin. The limit card sends
pick and message together (`switch_engine` in the `/agent/send` body).

Applying it reuses the auto-fresh rollover path: `_auto_fresh_handoff` builds
the text from the old vendor's transcript, `_dispatch_agent_internal` starts
the new vendor under the SAME session id. This module only decides when, takes
the chat over so nothing runs twice, and puts it back if the new vendor will
not start.

The takeover: a STUB session dict replaces the old one under the project lock.
It carries `_native_context_pending`, which every message route already refuses
on, so a second click or a second tab cannot start a second turn. The old dict
stays intact for the way back.

`engine_lineage` ([{provider, native_id, line, at, said}], oldest first) names the
vendors a chat already left. It is what lets a restart show the earlier turns
and lets a chat whose new vendor never wrote a transcript still hand over the
last one that did.

Agents never switch a chat: every entry point here is behind
`human_only_gate.refuse_non_human`, and a guarded chat (schedule, steward,
dispatch, workflow, hivemind) is refused even for a person until they make it
a regular chat.
"""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from functools import wraps
from typing import Any, Callable, Mapping

from flask import jsonify, make_response, request

from mc import allowance_state, codex_key_billing, engine_fallback, engine_selection, regular_chat, state
from mc import agent_log_version, agent_runtime, handoff_opening, handoff_turns, triggered_turns
from mc.core import TimestampedLines, _log, now_iso

CHOICE = 'engine_choice'
LINEAGE = 'engine_lineage'
_STUB_LINES = '_engine_switch_lines'
_STUB_TASK = '_engine_switch_task'
_STUB_SOURCE = '_engine_switch_source'
_OMITTED_RE = re.compile(r'\[(\d+) earlier turn\(s\) omitted for length\]')
_MODEL_RE = re.compile(r'[A-Za-z0-9._:/\[\]-]{1,80}')
_READ_ONLY_PREFIX = '[— read-only history'
_NO_HANDOFF = '[Continuing from'  # what `_auto_fresh_handoff` returns without a transcript

HEALTH_TTL_SECONDS = 30.0
_health: dict[str, tuple[float, bool, bool]] = {}
_health_lock = threading.Lock()

# request_id -> the answer already given, so a repeated click is not a repeat.
_answered: OrderedDict[str, dict[str, Any]] = OrderedDict()
_ANSWERED_MAX = 200


class SwitchRefused(RuntimeError):
    """The chat stays where it was; the text is shown to the person."""


# ── Fields on the session and its agent-log row ─────────────────────────────

def vendor_of(row: Mapping[str, Any]) -> str:
    return (row.get('provider') or 'claude').strip().lower()


def same_vendor(entry: Mapping[str, Any], prev: Mapping[str, Any]) -> bool:
    return vendor_of(entry) == vendor_of(prev)


def carry(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in (CHOICE, LINEAGE) if row.get(key)}


def inherit(entry: dict[str, Any], prev: Mapping[str, Any]) -> None:
    """Row upsert: a dict rebuilt after a restart has lost both fields. The
    history always stays; a pick only while the chat is still on that vendor."""
    if prev.get(LINEAGE) and not entry.get(LINEAGE):
        entry[LINEAGE] = prev[LINEAGE]
    if prev.get(CHOICE) and not entry.get(CHOICE) and same_vendor(entry, prev):
        entry[CHOICE] = prev[CHOICE]


def payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {CHOICE: row.get(CHOICE) or None}


def native_id_of(row: Mapping[str, Any]) -> str:
    key = 'claude_session_id' if vendor_of(row) == 'claude' else 'provider_session_id'
    return str(row.get(key) or '').strip()


# ── Hooks inside the dispatch path (agent_routes.py) ────────────────────────

def stub_of(session: Any) -> dict[str, Any] | None:
    return session if isinstance(session, dict) and _STUB_LINES in session else None


def handing_over(project_id: str, native_id: str) -> dict[str, Any] | None:
    """For a vendor with no transcript file (Gemini): the chat's own shown lines
    while it is between vendors. The live dict they came from is already out of
    `agent_sessions`, and the agent log only has the opening turn."""
    return next((s for s in list(state.agent_sessions.values())
                 if s.get('project_id') == project_id and s.get(_STUB_SOURCE) == native_id), None)


def row_task(session: Any, task: str) -> str:
    """The row's title: what the chat was called, not the handoff text."""
    stub = stub_of(session)
    return (stub.get(_STUB_TASK) or task) if stub else task


def seed_lines(session: Any, lines: list[str], ts: list[Any]) -> None:
    """Open the new vendor's log with everything the chat already showed.

    At creation, never by a later prepend: the live stream's cursor counts
    lines, so inserting above it would replay or skip turns in open tabs.
    """
    stub = stub_of(session)
    if stub is None:
        return
    if lines and not lines[0].startswith('\n'):
        lines[0] = type(lines[0])(f'\n{lines[0]}\n')
    earlier = stub[_STUB_LINES]
    lines[:0] = list(earlier)
    ts[:0] = list(getattr(earlier, 'ts', None) or [None] * len(earlier))


def adopt(session: dict[str, Any], stub: Mapping[str, Any]) -> None:
    """The non-Claude dispatch builds its own dict: give it what the chat keeps."""
    lines, ts = list(session['log_lines']), list(session['log_lines'].ts)
    seed_lines(stub, lines, ts)
    session['log_lines'] = TimestampedLines(lines, ts=ts)
    session.update(_kept(stub))


def _kept(stub: Mapping[str, Any]) -> dict[str, Any]:
    kept = {LINEAGE: stub[LINEAGE], 'task': stub[_STUB_TASK]}
    if stub.get('human_joined'):
        kept['human_joined'] = True
    return kept


# ── Which vendors can take the chat ─────────────────────────────────────────

def label_of(provider: str) -> str:
    try:
        name = agent_runtime.get_runtime(provider).display_name or provider
    except KeyError:
        return provider
    return {'claude': 'Claude', 'codex': 'Codex', 'gemini': 'Gemini', 'qwen': 'Qwen'}.get(
        provider, name)


def _ready(provider: str) -> tuple[bool, bool]:
    """(installed, signed in), remembered briefly: the check starts the CLI."""
    with _health_lock:
        hit = _health.get(provider)
        if hit and time.monotonic() - hit[0] < HEALTH_TTL_SECONDS:
            return hit[1], hit[2]
    try:
        health = agent_runtime.get_runtime(provider).health_check()
        found = bool(health.installed), bool(health.auth_state and health.auth_state.status == 'ok')
    except Exception as e:
        _log(f'[engine-switch] readiness check for {provider} failed: {e}', flush=True)
        found = False, False
    with _health_lock:
        _health[provider] = (time.monotonic(), found[0], found[1])
    return found


def _available(provider: str) -> bool:
    installed, signed_in = _ready(provider)
    return installed and signed_in


def model_refusal(provider: str, model: str) -> str:
    if model and engine_selection.model_provider_mismatch(provider, model):
        return f"The model '{model}' is not a {label_of(provider)} model."
    return ''


def target_refusal(provider: str, model: str = '') -> str:
    """Why `provider` cannot take the chat now, or ''. Never claims the one
    trial run an unverified allowance record allows: dispatch does that."""
    try:
        runtime = agent_runtime.get_runtime(provider)
    except KeyError:
        return f"Clayrune does not know the engine '{provider}'."
    label = label_of(provider)
    installed, signed_in = _ready(provider)
    if not installed:
        return f'{label} is not installed on this computer.'
    if not signed_in:
        return f'{label} is not signed in on this computer.'
    if not callable(getattr(runtime, 'extract_chat_turns', None)) and provider not in ('claude', 'gemini'):
        return f'Clayrune cannot carry a conversation to or from {label} yet.'
    if refusal := model_refusal(provider, model):
        return refusal
    key = allowance_state.blocking_key(provider, model)
    if allowance_state.get(key) is not None and key == provider:
        allowance_state.heal(provider, runtime.probe_allowance)
    on_key = codex_key_billing.gate(provider, model, native_model=False)
    if on_key is not None:
        return on_key
    entry = allowance_state.get(key)
    if entry is not None:
        return f'{label} is out of allowance ({allowance_state.resets_clause(entry)}).'
    return ''


def _models(provider: str) -> list[dict[str, str]]:
    runtime = agent_runtime.get_runtime(provider)
    return [{'id': value, 'label': label} for value, label in runtime.model_choices()]


def menu(current: str) -> list[dict[str, Any]]:
    """The model menu's groups: installed and signed-in vendors, own one first.

    The chat's own vendor stays listed even when its check fails: the person
    must still see what the chat runs on."""
    groups = []
    for runtime in agent_runtime.available_runtimes():
        name = runtime.name
        if name != current and not _available(name):
            continue
        blocked = '' if name == current else target_refusal(name)
        groups.append({'provider': name, 'label': label_of(name), 'current': name == current,
                       'models': _models(name), 'blocked': blocked})
    groups.sort(key=lambda g: not g['current'])
    return groups


def offer(blocked: str) -> dict[str, str] | None:
    """The first other vendor that can run now: the person's fallback order,
    then any signed-in vendor with allowance left. Gemini comes last there: it
    keeps no saved history to carry back."""
    order = [(e['provider'], e['model']) for e in engine_fallback.get_order(state.CONFIG)]
    order += [(name, '') for name in sorted(
        (r.name for r in agent_runtime.available_runtimes()), key=lambda name: name == 'gemini')]
    for provider, model in order:
        if provider != blocked and not target_refusal(provider, model):
            return {'provider': provider, 'model': model, 'label': label_of(provider),
                    'from_label': label_of(blocked)}
    return None


# ── The pick ────────────────────────────────────────────────────────────────

def parse_choice(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError('engine choice must be an object')
    provider, model = raw.get('provider'), raw.get('model') or ''
    if not isinstance(provider, str) or not provider.strip() or not isinstance(model, str):
        raise ValueError('engine choice needs a provider and a text model')
    model = model.strip()
    if model and not _MODEL_RE.fullmatch(model):
        raise ValueError('invalid model id')
    return {'provider': provider.strip().lower(), 'model': model}


def _project(project_id: str) -> dict[str, Any] | None:
    from mc.blueprints import agent_routes as ar
    project = ar.load_project(project_id)
    if not project and project_id == ar.INCOGNITO_PROJECT_ID:
        project = ar._ensure_incognito_project()
    return project


def _row(project_id: str, session_id: str) -> dict[str, Any]:
    from mc.blueprints import agent_routes as ar
    return next((e for e in ar._load_agent_log(project_id)
                 if e.get('session_id') == session_id), {})


def chat_refusal(record: Mapping[str, Any]) -> str:
    """Why this chat may not change vendor at all, or ''."""
    if regular_chat.guarded(record) or record.get('character_ref') or record.get('hivemind_id'):
        return (f'This chat belongs to an unattended run, so it stays on '
                f'{label_of(vendor_of(record))}. {regular_chat.GUIDANCE}')
    return ''


def set_choice(project_id: str, session_id: str, choice: dict[str, str] | None) -> None:
    """Remember the pick on the live session and, unless the chat is off the
    record, on its row, so a restart before the next message keeps it."""
    from mc.blueprints import agent_routes as ar

    def save(rows):
        row = next((r for r in rows if r.get('session_id') == session_id), None)
        if row is None:
            return
        if choice:
            row[CHOICE] = choice
        else:
            row.pop(CHOICE, None)

    with ar.get_manager(project_id).lock:
        session = state.agent_sessions.get(session_id)
        if not (session and (session.get('incognito') or session.get('housekeeping'))):
            ar._update_agent_log(project_id, save)
        if session is not None:
            if choice:
                session[CHOICE] = choice
            else:
                session.pop(CHOICE, None)


def pick(project_id: str, session_id: str, choice: dict[str, str]) -> dict[str, Any]:
    """Store a pick for another vendor. Raises SwitchRefused."""
    record = state.agent_sessions.get(session_id) or _row(project_id, session_id)
    if refusal := chat_refusal(record) or target_refusal(choice['provider'], choice['model']):
        raise SwitchRefused(refusal)
    set_choice(project_id, session_id, choice)
    return {'ok': True, 'session_id': session_id, 'pending': True, CHOICE: choice,
            'label': label_of(choice['provider'])}


def pin_model(project_id: str, session_id: str, model: str) -> None:
    """Same vendor: the next turn's CLI reads the pinned model. '' follows the
    vendor's default. (A live Claude chat goes through `agent_set_model`.)"""
    from mc.blueprints import agent_routes as ar

    record = state.agent_sessions.get(session_id) or _row(project_id, session_id)
    runs = model or engine_selection.resolve_model(
        vendor_of(record), state.CONFIG, _project(project_id) or {})[0]
    fields = {'pinned_model': model, 'model_auto_requested': not model, 'agent_model': runs}

    def save(rows):
        row = next((r for r in rows if r.get('session_id') == session_id), None)
        if row is not None:
            row.pop(CHOICE, None)
            row.update(fields)

    with ar.get_manager(project_id).lock:
        session = state.agent_sessions.get(session_id)
        if not (session and (session.get('incognito') or session.get('housekeeping'))):
            ar._update_agent_log(project_id, save)
        if session is not None:
            session.pop(CHOICE, None)
            session.update(fields)


# ── Applying it on the next message ─────────────────────────────────────────

def _source(ar: Any, pp: str, project_id: str, session_id: str,
            record: Mapping[str, Any]) -> tuple[str, str]:
    """(provider, native id) of the newest transcript this chat can read.

    Checked before anything is stopped. A vendor that was switched to and never
    wrote a transcript falls through to the one before it."""
    current = vendor_of(record)
    candidates = [(current, native_id_of(record)), (current, str(record.get('_rolled_from') or ''))]
    candidates += [(e.get('provider') or '', e.get('native_id') or '')
                   for e in reversed(record.get(LINEAGE) or [])]
    for provider, native in candidates:
        if not (provider and native):
            continue
        try:
            ar._build_handoff_context(pp, provider, native, project_id=project_id,
                                      session_id=session_id)
            return provider, native
        except (ValueError, KeyError, OSError) as e:
            _log(f'[engine-switch] {session_id[:12]}: no handoff from {provider} {native[:12]}: {e}')
    raise SwitchRefused(f'Clayrune could not read what was said on {label_of(current)}, so there is '
                        f'nothing to carry over. The chat stays on {label_of(current)}.')


def _omitted(handoff: str) -> int:
    """The count under the handoff's own header, never one quoted in the chat."""
    header = agent_runtime.HANDOFF_HEADER_RE.search(handoff)
    found = _OMITTED_RE.match(handoff[header.end():].lstrip()) if header else None
    return int(found.group(1)) if found else 0


def _said_here(lines: list[str], lineage: list[dict[str, Any]]) -> int:
    """How many of the shown user turns were said on the vendor being left."""
    start = 0
    if lineage and (last := lineage[-1].get('line')) in lines:
        start = len(lines) - lines[::-1].index(last)
    return sum(1 for line in lines[start:]
               if agent_runtime._SEED_LINE_RE.match((line or '').strip()))


def chat_line(provider: str, omitted: int, only_ends_of: str = '') -> str:
    if only_ends_of:
        return (f'[Now on {label_of(provider)}. {label_of(only_ends_of)} keeps no saved history, so only '
                'the first message and the last answer were carried over.]')
    line = f'Now on {label_of(provider)}. The conversation so far was carried over.'
    if omitted:
        line += (f' The oldest {omitted} messages were left out because the chat is long.'
                 if omitted > 1 else ' The oldest message was left out because the chat is long.')
    return f'[{line}]'


def _character_ref(record: Mapping[str, Any]) -> str:
    character = record.get('character') or {}
    scope = (character.get('scope') or 'global').strip().lower()
    name = (character.get('name') or '').strip()
    return f'{scope}:{name}' if name and scope in ('project', 'global') else ''


def _model_for(choice: Mapping[str, str], project: Mapping[str, Any],
               record: Mapping[str, Any]) -> str:
    """The new vendor's own model; '' lets dispatch resolve its default. Named
    outright only when the chat's character pins one: that pin belongs to the old
    vendor and dispatch would refuse the pair."""
    if choice['model'] or not (record.get('character') or {}).get('model'):
        return choice['model']
    provider = choice['provider']
    model = engine_selection.resolve_model(provider, state.CONFIG, project)[0]
    if not model:
        models = _models(provider)
        model = models[0]['id'] if models else ''
    return model


def _tree(ar: Any, pp: str, project_id: str, session_id: str, project: dict[str, Any],
          record: Mapping[str, Any], source: tuple[str, str]) -> dict[str, Any]:
    """Dispatch arguments that keep the chat in the folder it already works in."""
    from mc import resume_cwd
    live = '_agent_cwd' in record
    isolated = bool(record.get('_worktree_isolated') if live else record.get('worktree_isolated'))
    row = _row(project_id, session_id)
    owned = ar._isolated_resume_kwargs(project_id, session_id, project, logged=isolated,
                                       who='engine-switch', entry=row)
    if owned:
        return owned
    if live and record.get('_agent_cwd'):
        cwd = record['_agent_cwd']
    else:
        cwd = ar._resume_cwd_for(pp, source[1], source[0]) or pp
    if resume_cwd.is_worktree(cwd, pp):
        return {'agent_cwd_override': cwd, 'isolated_override': True,
                'borrowed_worktree_override': True}
    return {'agent_cwd_override': cwd}


def _shown_lines(ar: Any, project_id: str, session_id: str) -> TimestampedLines:
    """What a chat with no live session shows: the read-only rebuild, minus its
    closing note."""
    body = make_response(ar.reconstruct_dead_session(project_id, session_id)).get_json(silent=True) or {}
    lines = list(body.get('log_lines') or [])
    ts = list(body.get('log_line_ts') or [])
    if len(ts) != len(lines):
        ts = [None] * len(lines)
    if lines and str(lines[-1]).startswith(_READ_ONLY_PREFIX):
        lines.pop()
        ts.pop()
    return TimestampedLines(lines, ts=ts)


_BUSY_FLAGS = ('_native_context_pending', '_interrupting', '_dispatching_followup',
               '_respawn_in_flight', '_stdin_write_uncertain')


def _claim(ar: Any, project_id: str, session_id: str, stub: dict[str, Any],
           expected: dict[str, Any] | None) -> tuple[Any, bool]:
    """Put the stub in the old dict's place and retire the old CLI.
    Returns (process to kill, was a turn running)."""
    with ar.get_manager(project_id).lock:
        live = state.agent_sessions.get(session_id)
        if live is not expected or session_id in state.pending_launches:
            raise SwitchRefused('This chat just changed. Send the message again.')
        if live is None:
            agent_log_version.publish(state.agent_sessions, session_id, stub)
            return None, False
        if ar._lead_checkin.holds_send(live) or any(live.get(flag) for flag in _BUSY_FLAGS):
            raise SwitchRefused('This chat is starting a turn. Send the message again in a moment.')
        running = live.get('status') == 'running'
        # Its reader still runs its exit steps on this dict. They must not merge
        # or remove the tree the new vendor continues in, or call the turn done.
        live['_engine_switch_undo'] = {
            key: live.get(key) for key in
            ('_worktree_isolated', '_notify_session', '_notify_workflow', 'pending_followups')}
        live['_worktree_isolated'] = False
        live['_notify_session'], live['_notify_workflow'] = '', None
        stub[_STUB_LINES].extend(live['log_lines'], ts=getattr(live['log_lines'], 'ts', None))
        proc = (ar._stop_session(live, session_id, announce=False)
                if live.get('proc') is not None or live.get('mode') == 'B' else None)
        agent_log_version.publish(state.agent_sessions, session_id, stub)
        return proc, running


def _give_back(ar: Any, project_id: str, session_id: str, stub: dict[str, Any],
               old: dict[str, Any] | None, old_row: dict[str, Any], reason: str) -> None:
    """The new vendor did not start: the chat is again what it was. Its CLI is
    gone, so the next message resumes it the way a purged chat resumes."""
    def restore(rows):
        for i, row in enumerate(rows):
            if row.get('session_id') == session_id:
                rows[i] = {k: v for k, v in old_row.items() if k != CHOICE}
                if rows[i].get('status') in ('in_progress', 'idle'):
                    rows[i]['status'] = 'stopped'
                return

    with ar.get_manager(project_id).lock:
        current = state.agent_sessions.get(session_id)
        if current is not stub and current is not None and ar._session_proc_alive(current):
            _log(f'[engine-switch] {session_id[:12]}: a process is live after "{reason}"; left as is')
            return
        if old is None:
            state.agent_sessions.pop(session_id, None)
        else:
            old.update({k: v for k, v in old.pop('_engine_switch_undo', {}).items() if v is not None})
            old.pop(CHOICE, None)
            old.update(status='stopped', process_alive=False, proc=None)
            old['log_lines'].append(f'[{reason}]')
            agent_log_version.publish(state.agent_sessions, session_id, old)
        if old_row and not (old or old_row).get('incognito'):
            try:
                ar._update_agent_log(project_id, restore)
            except Exception as e:
                _log(f'[engine-switch] {session_id[:12]}: could not restore the row: {e}', flush=True)


def switch(project_id: str, session_id: str, choice: dict[str, str], message: str,
           body: Mapping[str, Any]) -> dict[str, Any]:
    """Move the chat and run `message` there. Raises SwitchRefused with the chat
    unchanged and the message not run."""
    from mc.blueprints import agent_routes as ar

    project = _project(project_id)
    if not project:
        raise SwitchRefused('project not found')
    pp = project.get('project_path', '')
    old = state.agent_sessions.get(session_id)
    old_row = dict(_row(project_id, session_id))
    record: Mapping[str, Any] = old if old is not None else old_row
    if not record or (old is not None and old.get('project_id') != project_id):
        raise SwitchRefused('This chat has no saved history to carry over.')
    target = choice['provider']
    if refusal := chat_refusal(record) or target_refusal(target, choice['model']):
        raise SwitchRefused(refusal)
    origin = vendor_of(record)
    source = _source(ar, pp, project_id, session_id, record)
    model = _model_for(choice, project, record)
    tree = _tree(ar, pp, project_id, session_id, project, record, source)
    incognito = bool(record.get('incognito'))

    lines = TimestampedLines() if old is not None else _shown_lines(ar, project_id, session_id)
    stub: dict[str, Any] = {
        'session_id': session_id, 'project_id': project_id, 'provider': target,
        'status': 'running', 'proc': None, 'process_alive': False, 'mode': 'A',
        'task': record.get('task') or message, 'started_at': record.get('started_at') or now_iso(),
        'incognito': incognito, 'character': record.get('character'),
        'human_joined': bool(record.get('human_joined')),
        'last_output_time': time.time(), 'last_status_change_time': time.time(),
        'log_lines': lines, '_native_context_pending': True,
        **regular_chat.carry(record), **ar._credits_session.snapshot(dict(record)),
        _STUB_LINES: lines, _STUB_TASK: record.get('task') or message,
        LINEAGE: list(record.get(LINEAGE) or []),
        **({_STUB_SOURCE: source[1]} if source[0] == 'gemini' else {}),
    }
    proc, was_running = _claim(ar, project_id, session_id, stub, old)
    try:
        if proc is not None:
            ar._kill_agent_proc(proc)
            if proc.poll() is None:
                raise SwitchRefused(f'{label_of(origin)} is still closing. Send the message again shortly.')
        cwd = tree.get('agent_cwd_override') or pp
        mid_turn = ar._midturn.build_roll_state_block(old, cwd) if was_running and old else ''
        handoff, _, activity = ar._auto_fresh_handoff(
            pp, source[0], source[1], project_id, session_id,
            reason='engine_switch', detail=label_of(target), quoted=mid_turn)
        if handoff.startswith(_NO_HANDOFF):
            raise SwitchRefused(f'Clayrune could not read what was said on {label_of(origin)}.')
        # A vendor without transcripts has only what the live chat still showed.
        ends_only = source[0] if old is None and source[0] == origin == 'gemini' else ''
        line = chat_line(target, _omitted(handoff), ends_only)
        said = _said_here(list(lines), stub[LINEAGE])
        lines.append(line)
        if native := native_id_of(record):
            stub[LINEAGE].append({'provider': origin, 'native_id': native,
                                  'line': line, 'at': now_iso(), 'said': said})
        queued = list(((old or {}).get('_engine_switch_undo') or {}).get('pending_followups') or [])
        words = '\n\n'.join([*map(str, queued), ar._apply_mobile_brief(message, dict(body))])
        spawned_by = record.get('_spawned_by') if old is not None else ar._durable_spawner_of_record(old_row)
        landed = ar._dispatch_agent_internal(
            project_id, '\n\n'.join(part for part in (handoff, mid_turn, words) if part),
            reuse_session_id=session_id, session_dict_override=stub,
            provider_override=target, model_override=model, display_task=message,
            character=_character_ref(record), incognito=incognito,
            trigger_type=record.get('trigger_type') or 'manual',
            trigger_id=record.get('trigger_id') or '', source=record.get('source') or '',
            spawned_by=spawned_by or '', tier_fallback_once=True,
            session_metadata={'_native_context_pending': False, '_turn_owner': 'human',
                              **regular_chat.carry(record), **_kept(stub)},
            **tree)
        if landed != session_id:
            _log(f'[engine-switch] {session_id[:12]} landed on {landed}', level='error')
    except Exception as e:
        reason = (str(e) if isinstance(e, SwitchRefused)
                  else f'{label_of(target)} did not start: {str(e).splitlines()[0] if str(e) else type(e).__name__}')
        _log(f'[engine-switch] {project_id}/{session_id[:12]} {origin} -> {target} failed: {e}', flush=True)
        _give_back(ar, project_id, session_id, stub, old, old_row, reason)
        raise SwitchRefused(reason) from e
    current = state.agent_sessions.get(session_id) or {}
    for key in (_STUB_LINES, _STUB_TASK, _STUB_SOURCE, CHOICE):
        current.pop(key, None)
    if not incognito:
        ar._log_agent_activity(project_id, activity)
    return {'ok': True, 'session_id': session_id, 'route': 'engine-switch',
            'model': current.get('agent_model') or model, 'pinned_model': current.get('pinned_model') or '',
            'provider': target, 'engine_switched': {'from': origin, 'to': target, 'line': line}}


# ── Around /agent/send and /agent/dispatch ──────────────────────────────────

def _pending_choice(project_id: str, session_id: str) -> dict[str, str] | None:
    """The stored pick, or the chat's own vendor when a crash left it between
    vendors: moved, but killed before the new one wrote its id."""
    live = state.agent_sessions.get(session_id)
    if live is not None:
        return live.get(CHOICE) if live.get('project_id') == project_id else None
    row = _row(project_id, session_id)
    if row.get(CHOICE):
        return row[CHOICE]
    if row.get(LINEAGE) and not native_id_of(row):
        return {'provider': vendor_of(row), 'model': row.get('pinned_model') or ''}
    return None


def _answer(request_id: str, response: dict[str, Any]) -> None:
    if request_id:
        with _health_lock:
            _answered[request_id] = response
            while len(_answered) > _ANSWERED_MAX:
                _answered.popitem(last=False)


def _apply(project_id: str, session_id: str, choice: dict[str, str], message: str,
           body: Mapping[str, Any]):
    raw_id = (body.get('switch_engine') or {}).get('request_id') if body.get('switch_engine') else ''
    request_id = f'{session_id}:{raw_id}' if isinstance(raw_id, str) and raw_id else ''
    with _health_lock:
        done = _answered.get(request_id) if request_id else None
    if done:
        return jsonify({**done, 'duplicate': True})
    live = state.agent_sessions.get(session_id)
    if live is not None and stub_of(live) is not None:
        return jsonify(ok=False, delivered=False, session_id=session_id, engine_switch_refused=True,
                       error=f'This chat is already moving to {label_of(vendor_of(live))}.'), 409
    try:
        result = switch(project_id, session_id, choice, message, body)
    except SwitchRefused as e:
        # The pick is spent: sending again goes to the vendor the chat is on.
        try:
            set_choice(project_id, session_id, None)
        except Exception as clear_error:
            _log(f'[engine-switch] could not clear the pick: {clear_error}', flush=True)
        return jsonify(ok=False, delivered=False, session_id=session_id,
                       engine_switch_refused=True, error=str(e)), 409
    _answer(request_id, result)
    return jsonify(result)


def _is_person() -> bool:
    from mc.human_only_gate import refuse_non_human
    return refuse_non_human('switch a chat to another engine') is None


def on_send(view: Callable) -> Callable:
    """Apply a pending pick before the send route chooses where a message goes."""
    @wraps(view)
    def run(project_id, *args, **kwargs):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return view(project_id, *args, **kwargs)
        from mc.blueprints import agent_routes as ar
        named = str(body.get('session_id') or '').strip()
        message = str(body.get('message') or '').strip()
        asked = body.get('switch_engine')
        if named and message:
            session_id = ar._resolve_conversation_owner(project_id, named) or named
            choice = None
            if asked is not None:
                from mc.human_only_gate import refuse_non_human
                if refusal := refuse_non_human('switch a chat to another engine'):
                    return refusal
                try:
                    choice = parse_choice(asked)
                except ValueError as e:
                    return jsonify(error=str(e)), 400
            elif (stored := _pending_choice(project_id, session_id)) and _is_person():
                choice = stored
            if choice:
                live = state.agent_sessions.get(session_id)
                record = live or _row(project_id, session_id)
                raw_id = asked.get('request_id') if asked else ''
                repeated = bool(raw_id) and f'{session_id}:{raw_id}' in _answered
                between = live is None and record.get(LINEAGE) and not native_id_of(record)
                if (choice['provider'] != vendor_of(record) or between or repeated
                        or stub_of(live) is not None):
                    return _apply(project_id, session_id, choice, message, body)
                set_choice(project_id, session_id, None)
            if refused := _cold_refusal(project_id, session_id):
                return with_offer(refused)
        return with_offer(view(project_id, *args, **kwargs))
    return run


def _cold_refusal(project_id: str, session_id: str) -> Any:
    """The follow-up route's allowance refusal, for a chat that is not running.

    Reviving one never asked about allowance: its CLI started, failed on the
    limit, and only the next message got the card. Refuses only when another
    vendor can take the chat; otherwise the revive goes ahead as before."""
    if session_id in state.agent_sessions:
        return None
    row = _row(project_id, session_id)
    vendor = vendor_of(row) if row else ''
    if not vendor or allowance_state.get(vendor) is None or not _is_person() or chat_refusal(row):
        return None
    if offer(vendor) is None:
        return None
    from mc.blueprints import agent_routes as ar
    refusal = ar._allowance_refusal(vendor, user_initiated=True,
                                    model=ar._continuation_model(row) if vendor == 'codex' else '')
    if not refusal or (vendor == 'claude' and ar._credits_session.would_bill_credits(
            row.get('trigger_type'), row.get('spawned_by_session_id'), None,
            row.get('pinned_model') or row.get('agent_model') or '', billing=row.get('billing') or '',
            billing_preference=row.get('billing_preference') or 'auto')):
        return None
    return jsonify(error=refusal, allowance_exhausted=True, vendor=vendor), 409


def offers(view: Callable) -> Callable:
    """`/agent/dispatch`: a new chat refused for allowance gets the offer too."""
    @wraps(view)
    def run(project_id, *args, **kwargs):
        return with_offer(view(project_id, *args, **kwargs))
    return run


def _offer_context(body: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """(blocked vendor, what the chat is) for the request that was refused."""
    from mc.blueprints import agent_routes as ar
    project_id = (request.view_args or {}).get('project_id', '')
    sent = request.get_json(silent=True) or {}
    record: dict[str, Any] = {}
    if sid := str(sent.get('session_id') or ''):
        record = dict(state.agent_sessions.get(sid) or _row(project_id, sid))
    elif sent.get('character'):
        project = ar.load_project(project_id) or {}
        character, _ = ar._resolve_character(project.get('project_path', ''), sent['character'], project)
        record = {'character': character}
    blocked = body.get('blocked_provider') or body.get('vendor') or (vendor_of(record) if sid else '')
    return str(blocked), record


def with_offer(result: Any) -> Any:
    """Add "Continue on <vendor>" to a refusal that a whole vendor's allowance
    caused. A lower tier of the same vendor keeps its own card."""
    response = make_response(result)
    if response.status_code < 400:
        return result
    body = response.get_json(silent=True)
    if not (isinstance(body, dict) and (body.get('allowance_blocked') or body.get('allowance_exhausted'))
            and not body.get('tier_fallback') and _is_person()):
        return result
    try:
        blocked, record = _offer_context(body)
        found = offer(blocked) if blocked and not chat_refusal(record) else None
        if not found:
            return result
        project = _project((request.view_args or {}).get('project_id', '')) or {}
        found['model'] = _model_for(found, project, record)
    except Exception as e:
        # The refusal itself must still reach the person.
        _log(f'[engine-switch] could not build the offer: {e}', flush=True)
        return result
    entry = allowance_state.get(blocked)
    why = (f"{found['from_label']} is out of allowance ({allowance_state.resets_clause(entry)})."
           if entry else f"{found['from_label']} has no allowance left for this model.")
    found['prompt'] = f"{why} Continue on {found['label']}?"
    body['engine_offer'] = found
    return jsonify(body), response.status_code


# ── Reading a switched chat back ────────────────────────────────────────────

def _carried_turns(project_path: str, step: Mapping[str, Any],
                   successor: tuple[str, str]) -> list[tuple[str, str]]:
    """The turns said on a vendor that kept no transcript, read back from the
    handoff that opens the next vendor's."""
    runtime = agent_runtime.get_runtime(successor[0])
    path = runtime.transcript_path(project_path, successor[1]) if successor[1] else None
    if not path:
        return []
    if successor[0] == 'claude':
        parsed = runtime.parse_transcript_file(path, user_text_cap=None)  # pyright: ignore[reportAttributeAccessIssue]
        opening = next((m.get('text') or '' for m in parsed if m.get('role') == 'user'), '')
    else:
        opening = handoff_opening.raw_opening(successor[0], path)
    turns = handoff_turns.carried(opening, step.get('native_id') or '')
    # Its shown lines also held the vendors before it; those are read from
    # their own transcripts.
    said = [i for i, (role, _) in enumerate(turns) if role == 'user']
    count = step.get('said')
    if isinstance(count, int) and 0 <= count < len(said):
        turns = turns[said[-count]:] if count else []
    return turns


def earlier_lines(project_path: str, row: Mapping[str, Any]) -> tuple[list[str], list[Any]]:
    """The turns said on the vendors this chat left, each closed by the line the
    chat showed at the switch. Best effort per vendor: one unreadable transcript
    leaves its switch line, never an error."""
    from mc.blueprints import agent_routes as ar
    user = state.CONFIG.get('user_name') or 'User'
    lines: list[str] = []
    ts: list[Any] = []
    steps = list(row.get(LINEAGE) or [])
    after = [(s.get('provider') or '', s.get('native_id') or '') for s in steps[1:]]
    after.append((vendor_of(row), native_id_of(row)))
    for step, successor in zip(steps, after):
        provider, native = step.get('provider') or '', step.get('native_id') or ''
        try:
            if provider == 'claude':
                got, got_ts = ar._transcript_buffer_lines_and_ts(project_path, native, user, max_messages=300)
                lines.extend(got)
                ts.extend(got_ts)
            else:
                runtime = agent_runtime.get_runtime(provider)
                path = runtime.transcript_path(project_path, native)
                turns = (runtime.extract_chat_turns_with_ts(path) if path else  # pyright: ignore[reportAttributeAccessIssue]
                         [(role, text, None) for role, text in
                          _carried_turns(project_path, step, successor)])
                for role, text, at in handoff_opening.shown(turns):
                    lines.append(triggered_turns.user_turn_line(user, text) if role == 'user' else text)
                    ts.append(at)
        except Exception as e:
            _log(f'[engine-switch] earlier turns on {provider} {native[:12]} unreadable: {e}', flush=True)
        lines.append(step.get('line') or f'[Moved on from {label_of(provider)}]')
        ts.append(step.get('at'))
    return lines, ts


def on_reconstruct(view: Callable) -> Callable:
    """Put the earlier vendors' turns back on top of a rebuilt chat."""
    @wraps(view)
    def run(project_id, session_id, *args, **kwargs):
        result = view(project_id, session_id, *args, **kwargs)
        row = _row(project_id, session_id)
        if not (row.get(LINEAGE) or row.get(CHOICE)):
            return result
        response = make_response(result)
        body = response.get_json(silent=True) or {}
        if not row.get(LINEAGE):
            return jsonify({'provider': vendor_of(row), **body, **payload(row)}), response.status_code
        # 404: moved, then killed before the new vendor wrote anything.
        if response.status_code not in (200, 404) or body.get('canonical'):
            return result
        from mc.blueprints import agent_routes as ar
        project = ar.load_project(project_id) or {}
        lines, ts = earlier_lines(project.get('project_path', ''), row)
        shown = list(body.get('log_lines') or [])
        shown_ts = list(body.get('log_line_ts') or [])
        if len(shown_ts) != len(shown):
            shown_ts = [None] * len(shown)
        if response.status_code == 404:
            shown = [f'{_READ_ONLY_PREFIX}; send a message to resume this session —]']
            shown_ts = [None]
            body = {'session_id': session_id, 'claude_session_id': '', 'task': row.get('task', ''),
                    'started_at': row.get('started_at', ''), 'read_only': True, 'resumable': True,
                    'provider': vendor_of(row), **regular_chat.payload(row), **payload(row)}
        body.update(provider=vendor_of(row), log_lines=lines + shown,
                    log_line_ts=ts + shown_ts, **payload(row))
        return jsonify(body)
    return run


def fold_rows(rows: list[dict[str, Any]], records: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One conversation row per switched chat: each vendor's own history file
    would otherwise list its part as a separate conversation. The newest row
    stays (`rows` keeps its order)."""
    owner: dict[str, str] = {}
    for record in records:
        sid = record.get('session_id') or ''
        if sid and record.get(LINEAGE):
            owner[sid] = sid
            for native in [native_id_of(record),
                           *(str(step.get('native_id') or '') for step in record[LINEAGE])]:
                if native:
                    owner[native] = sid
    if not owner:
        return rows

    def chat_of(row: Mapping[str, Any]) -> str:
        return next((owner[str(row.get(key))] for key in
                     ('mc_session_id', 'session_id', 'provider_session_id', 'claude_session_id')
                     if row.get(key) and str(row.get(key)) in owner), '')

    head: dict[str, int] = {}
    for i, row in enumerate(rows):
        sid = chat_of(row)
        # The row that knows the chat id is the one that opens the chat.
        if sid and (sid not in head or (row.get('mc_session_id') == sid
                                        and rows[head[sid]].get('mc_session_id') != sid)):
            head[sid] = i
    kept = {i: dict(rows[i]) for i in head.values()}
    for i, row in enumerate(rows):
        sid = chat_of(row)
        if sid and head[sid] != i and row.get('rolled_from'):
            # Older parts of a vendor's own rollover chain stay reachable.
            top = kept[head[sid]]
            top['rolled_from'] = [*row['rolled_from'], *(top.get('rolled_from') or [])]
    return [kept.get(i, row) for i, row in enumerate(rows)
            if not (sid := chat_of(row)) or head[sid] == i]
