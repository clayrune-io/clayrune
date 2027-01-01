"""Detect Claude Code turns appended while Clayrune's process is idle.

The anchor is the UUID of the latest main-conversation assistant row emitted
by this process. Claude Code 2.1.358 writes that same UUID to the JSONL file.
Blocks of a single assistant reply can have separate row UUIDs, so its API
message ID also identifies late blocks from that reply. Claude preserves the
UUID supplied on stdin, so our own prompts (even if they produce no reply)
can be skipped as well. Entries after the anchor count only if they are real
user prompts or main-thread model output.
The PID and native session ID bind the anchor to its writer, including when
the same shim is adopted after a server restart. File size and modification
time carry no information about who wrote a turn.

This guards turns completed elsewhere before the check. Excluding a second
writer that starts during the send requires a separate presence policy.
"""

from collections.abc import Iterator
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, BinaryIO, Callable
from uuid import uuid4

from mc.core import _log


_ANCHOR = '_native_chat_anchor'
_OWN_PROMPTS = '_native_chat_own_prompts'
REFRESHING = '_native_chat_refreshing'
REFRESH_PENDING = 'Claude is loading outside turns. Send again when it is ready.'
REFRESH_NOTE = '[Claude Code added turns. Resuming the conversation with them.]'
_TAIL_LIMIT = 1024 * 1024
_CHUNK_SIZE = 32 * 1024
_CLOSE_SECONDS = 5.0
_PROMPT_HISTORY = 64


def _message(row: dict[str, Any]) -> dict[str, Any]:
    message = row.get('message')
    if not isinstance(message, dict) or message.get('role') != row.get('type'):
        raise ValueError('unrecognised transcript message envelope')
    return message


def _is_turn_row(row: dict[str, Any]) -> bool:
    kind = row.get('type')
    if kind not in ('user', 'assistant') or any(row.get(key) for key in (
        'isSidechain', 'parent_tool_use_id', 'parentToolUseID', 'isMeta',
        'isSynthetic', 'isCompactSummary', 'isVisibleInTranscriptOnly', 'isApiErrorMessage',
    )):
        return False
    if (row.get('madeBy') in ('harness', 'synthetic')
            or row.get('rowSource') in ('harness', 'hook')
            or row.get('promptSource') == 'system'):
        return False
    content = _message(row).get('content')
    if kind == 'user' and isinstance(content, str):
        return bool(content.strip())
    if not isinstance(content, list):
        raise ValueError('unrecognised transcript message content')
    blocks = ('text', 'image', 'document') if kind == 'user' else (
        'text', 'thinking', 'redacted_thinking', 'tool_use', 'server_tool_use',
    )
    return any(isinstance(block, dict) and block.get('type') in blocks for block in content)


def note_assistant(session: dict[str, Any], proc: Any, event: dict[str, Any]) -> None:
    """Remember the identity from this process's stream, before it goes idle."""
    if session.get('proc') is not proc or event.get('type') != 'assistant':
        return
    uuid, native_id = event.get('uuid'), event.get('session_id')
    if not isinstance(uuid, str) or not uuid or not isinstance(native_id, str) or not native_id:
        return
    try:
        if _is_turn_row(event):
            message_id = _message(event).get('id')
            session[_ANCHOR] = [proc.pid, native_id, uuid,
                                message_id if isinstance(message_id, str) else '']
    except ValueError as exc:
        _log(f'[native-chat-freshness] assistant stream format changed: {exc}')


def user_packet(session: dict[str, Any], content: str) -> str:
    """Serialize a Claude input while retaining its process-owned identity."""
    pid = getattr(session.get('proc'), 'pid', None)
    anchor = session.get(_ANCHOR)
    frame: dict[str, Any] = {'type': 'user', 'message': {'role': 'user', 'content': content}}
    if anchor and anchor[:2] == [pid, session.get('claude_session_id')]:
        uuid = str(uuid4())
        prior_pid, recent = session.get(_OWN_PROMPTS, (None, []))
        if prior_pid != pid:
            recent = []
        session[_OWN_PROMPTS] = [pid, [*recent, uuid][-_PROMPT_HISTORY:]]
        frame['uuid'] = uuid
    return json.dumps(frame) + '\n'


def _tail_rows(file: BinaryIO) -> Iterator[bytes]:
    """Walk whole lines backwards from a single EOF, within the read budget."""
    position = file.seek(0, os.SEEK_END)
    limit = max(0, position - _TAIL_LIMIT)
    prefix = b''
    while position > limit:
        start = max(limit, position - _CHUNK_SIZE)
        file.seek(start)
        data = file.read(position - start)
        if len(data) != position - start:
            raise ValueError('transcript changed while reading its tail')
        prefix, *lines = (data + prefix).split(b'\n')
        yield from reversed(lines)
        position = start
    if limit == 0:
        yield prefix


def has_outside_turn(path: Path, own_uuid: str, own_message_id: str,
                     own_prompts: frozenset[str] = frozenset()) -> bool:
    """Compare the observed turn identities. Raise if the anchor cannot be read."""
    outside = False
    with path.open('rb') as file:
        for raw in _tail_rows(file):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except (ValueError, UnicodeError):
                raise ValueError('invalid JSON in transcript tail') from None
            if not isinstance(row, dict) or not isinstance(row.get('type'), str):
                raise ValueError('unrecognised transcript row')
            if row.get('type') == 'assistant' and row.get('uuid') == own_uuid:
                return outside
            if not _is_turn_row(row):
                continue
            if (row.get('type') == 'assistant' and own_message_id
                    and _message(row).get('id') == own_message_id):
                continue
            if not isinstance(row.get('uuid'), str) or not row['uuid']:
                raise ValueError('unrecognised transcript turn identity')
            if row['type'] == 'user' and row['uuid'] in own_prompts:
                continue
            outside = True
    raise ValueError('last streamed assistant UUID absent from transcript tail')


def is_stale(session: dict[str, Any], project_path: str) -> bool:
    """Best-effort pre-send check. Call while the warm session is still idle."""
    if (session.get('mode') != 'B' or not session.get('process_alive')
            or session.get('status') != 'idle'
            or (session.get('provider') or 'claude').lower() != 'claude'):
        return False
    from mc.agent_runtime import get_runtime

    native_id = session.get('claude_session_id')
    anchor = session.get(_ANCHOR)
    proc = session.get('proc')
    try:
        if not native_id or not proc or not anchor or anchor[:2] != [proc.pid, native_id]:
            raise ValueError('no assistant UUID recorded for the warm process')
        path = get_runtime('claude').transcript_path(session.get('_agent_cwd') or project_path,
                                                    native_id)
        if path is None:
            raise FileNotFoundError('native transcript not found')
        prompt_pid, own_prompts = session.get(_OWN_PROMPTS, (None, []))
        return has_outside_turn(path, anchor[2], anchor[3],
                                frozenset(own_prompts if prompt_pid == proc.pid else ()))
    except (OSError, ValueError, IndexError) as exc:
        _log(f'[native-chat-freshness] {session.get("session_id", "")[:12]}: {exc}')
        return False


def retire(proc: Any, close: Callable[..., None], kill: Callable[[Any], None]) -> None:
    """Give the old writer EOF and wait before launching the replacement.

    Call outside the project lock. Use the existing bounded close and process
    tree teardown so a stuck writer cannot hold the send indefinitely.
    """
    if proc.poll() is not None:
        return
    close(proc, context='native-chat-refresh')
    try:
        proc.wait(timeout=_CLOSE_SECONDS)
    except subprocess.TimeoutExpired:
        _log(f'[native-chat-freshness] PID {proc.pid} did not exit after stdin close')
        kill(proc)
        if proc.poll() is None:
            raise RuntimeError('Claude Code process did not exit before resume')


def begin_refresh(session: dict[str, Any], *, announce: bool = True) -> None:
    session[REFRESHING] = True
    if announce:
        session['log_lines'].append(REFRESH_NOTE)


def retire_for_resume(session: dict[str, Any], proc: Any, manager: Any) -> bool:
    """Retire the old process and re-check ownership after the graceful wait."""
    from mc.blueprints import agent_routes as ar

    retire(proc, ar._bounded_stdin_close, ar._kill_agent_proc)
    with manager.lock:
        ar._unregister_process(proc.pid)
        if (ar.agent_sessions.get(session['session_id']) is session
                and session.get('proc') is proc and session.get('status') != 'stopped'):
            session['process_alive'] = False
            return True
        session.pop('_respawn_in_flight', None)
        return False


def claim_scheduled_refresh(session: dict[str, Any], project_path: str) -> bool:
    """Claim an idle scheduled send under its project lock."""
    if not is_stale(session, project_path):
        return False
    begin_refresh(session, announce=False)
    session['_respawn_in_flight'] = time.time()
    return True


def revival_entry(entry: dict[str, Any] | None, session: dict[str, Any]) -> dict[str, Any]:
    """Use the current live writer's settings where a logged snapshot can lag."""
    fields = ('session_id', 'claude_session_id', 'incognito', 'pinned_model', 'model', 'agent_model',
              'model_source', 'model_auto_requested', 'requested_effort', 'provider',
              'trigger_type', 'trigger_id', 'source', 'project_generation', 'character')
    return {**(entry or {}), **{key: session[key] for key in fields if key in session},
            'agent_cwd': session.get('_agent_cwd') or '',
            'worktree_borrowed': bool(session.get('_worktree_borrowed')),
            'worktree_isolated': bool(session.get('_worktree_isolated'))}


def history(session: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    log = session['log_lines']
    lines = list(log)
    timestamps = getattr(log, 'ts', None)
    return lines, list(timestamps) if timestamps is not None else [None] * len(lines)


def resume_scheduled(session: dict[str, Any], manager: Any, revive: Callable[..., Any],
                     task: str, project: dict[str, Any], **options: Any) -> Any:
    """Retire the stale writer before the scheduler's normal revival path."""
    from mc.blueprints import agent_routes as ar

    proc = session['proc']
    try:
        try:
            claimed = retire_for_resume(session, proc, manager)
        except (OSError, RuntimeError) as exc:
            raise ar.ReviveDeliveryError(f'Claude transcript refresh could not retire the old process: {exc}') from exc
        if not claimed:
            raise ar.ReviveDeliveryError('Claude session stopped before the scheduled turn was sent')
        revived = revive(session['project_id'], session['session_id'], task, project,
                         native_refresh=session, **options)
        if not revived:
            raise ar.ReviveDeliveryError('Claude transcript refresh could not resume the scheduled turn')
        return revived
    finally:
        with manager.lock:
            session.pop(REFRESHING, None)
            session.pop('_respawn_in_flight', None)


def dispatch_refresh(
    session: dict[str, Any],
    respawn: Callable[[], dict[str, str] | None],
    run_followup: Callable[..., None],
    environ: dict[str, Any],
    *, durable: bool,
) -> dict[str, str]:
    """Keep the old writer claimed through the new writer's actual stdin ack."""
    from mc.pending_delivery import complete_or_defer

    result = {'ack': 'pending'}

    def deliver() -> None:
        try:
            ack = respawn()
            result.update(ack or {
                'ack': 'failed', 'error': 'Claude transcript refresh did not deliver the message',
            })
        finally:
            session.pop(REFRESHING, None)

    if not durable:
        run_followup(deliver)
        return {}
    if environ.get('clayrune.defer_delivery_ack'):
        environ['clayrune.pending_delivery_ack'] = result
        complete_or_defer(deliver)
    else:
        deliver()
    return {'stdin_write_ack': result['ack'], **({'error': result['error']} if 'error' in result else {})}
