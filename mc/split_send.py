"""Identity and durable handoffs for a waiting human chat message."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4

from mc.atomic_json import write_json_atomic
from mc.claude_cli_min_version import version_tuple
from mc.triggered_turns import UserTurnLine

SOURCE = 'split-send'
IDS = re.compile(r'[0-9a-f-]{36}\Z')
TIMEOUT = 3.0
LINE_IDS = 'split_message_ids'


class WaitingMessage(str):
    """A string for existing queue consumers, with identity for withdrawal."""

    def __new__(cls, text: str):
        obj = super().__new__(cls, text)
        obj.message_id = str(uuid4())
        return obj

    message_id: str


def eligible(session: dict, route: str) -> bool:
    if session.get('incognito') or session.get('housekeeping') or session.get('_split_rolling'):
        return False
    if route == 'queue':
        return True
    return session.get('_split_cli') == session.get('proc') and session.get('_split_cli') is not None


def track(session: dict, message: str, route: str, content: str = '') -> WaitingMessage:
    text = WaitingMessage(message)
    session.setdefault('_split_waiting', {})[text.message_id] = {
        'text': text, 'route': route, 'content': content, 'proc': session.get('proc'),
        'state': 'waiting' if route == 'queue' else 'sent',
    }
    return text


class SplitUserTurnLine(UserTurnLine):
    """A normal user line with a live bubble identity outside its text."""

    message_id: str


def bind_line(line: UserTurnLine, message: str) -> UserTurnLine:
    return _identified_line(line, message.message_id) if isinstance(message, WaitingMessage) else line


def _identified_line(line: UserTurnLine, message_id: str) -> SplitUserTurnLine:
    bound = SplitUserTurnLine(line)
    bound.message_id = message_id
    return bound


def line_ids(lines: list) -> dict[str, str]:
    return {str(index): line.message_id for index, line in enumerate(lines)
            if isinstance(line, SplitUserTurnLine)}


def restore_line_ids(lines: list, ids: Any) -> None:
    if not isinstance(ids, dict):
        return
    for index, line in enumerate(lines):
        message_id = ids.get(str(index))
        if isinstance(line, UserTurnLine) and isinstance(message_id, str) and IDS.fullmatch(message_id):
            lines[index] = _identified_line(line, message_id)


def queue_index(session: dict, text: str) -> int | None:
    return next((i for i, item in enumerate(session.get('pending_followups', ())) if item is text), None)


def waiting(session: dict, item: dict) -> bool:
    if item['state'] == 'parked':
        return True
    if item['route'] == 'queue':
        return queue_index(session, item['text']) is not None
    return item['state'] == 'waiting' and item['proc'] is session.get('proc')


def cancel_packet(message_id: str, request_id: str) -> str:
    return json.dumps({'type': 'control_request', 'request_id': request_id, 'request': {
        'subtype': 'cancel_async_message', 'message_uuid': message_id,
    }}) + '\n'


class Store:
    """One atomically replaced record per move, outside the project registry."""

    def __init__(self, path: Path):
        self.path = path

    def project_dir(self, project: str) -> Path:
        return self.path / project.encode().hex()

    def get(self, project: str, message_id: str) -> dict | None:
        if not IDS.fullmatch(message_id):
            return None
        try:
            return json.loads((self.project_dir(project) / f'{message_id}.json').read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None

    def save(self, project: str, record: dict) -> None:
        folder = self.project_dir(project)
        folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(folder / f"{record['id']}.json", record)

    def records(self, project: str):
        for path in self.project_dir(project).glob('*.json'):
            record = self.get(project, path.stem)
            if record is not None:
                yield record


def record_for(session: dict, message_id: str, item: dict, effort: str) -> dict:
    return {
        'id': message_id, 'parent': session['session_id'], 'child': uuid4().hex[:12],
        'text': str(item['text']), 'parent_task': str(session.get('_mt_turn_prompt')
                                                    or session.get('task') or '')[:600],
        'provider': session.get('provider') or 'claude',
        'model': session.get('observed_model') or session.get('model') or session.get('agent_model') or '',
        'character': session.get('character'), 'effort': effort,
        'phase': 'withdrawing', 'request': str(uuid4()), 'until': time.time() + TIMEOUT,
        'wire_id': item.get('wire_id', message_id),
        'native_id': session.get('claude_session_id', ''),
    }


def public(record: dict) -> dict:
    phase = record['phase']
    if phase == 'withdrawing' and time.time() >= record['until']:
        phase = 'unconfirmed'
    if phase == 'parked':
        phase = 'withdrawn'
    if phase in ('replaying', 'rolling'):
        phase = 'unconfirmed'
    if phase == 'launching' and (record.get('server_pid') != os.getpid() or time.time() >= record['until']):
        phase = 'launch_unknown'
    return {'id': record['id'], 'phase': phase, 'text': record['text'],
            'child': record['child'] if phase == 'moved' else '', 'parent': record['parent']}


def flow_event(session: dict, proc: Any, frame: dict) -> tuple[str, str] | None:
    """Match evidence only to the process and UUID/request that owned it."""
    kind = frame.get('type')
    if kind == 'system' and frame.get('subtype') == 'init':
        version = version_tuple(frame.get('claude_code_version') or frame.get('cli_version') or frame.get('version'))
        if version and version >= (2, 1, 358):
            session['_split_cli'] = proc
        return None
    items = session.get('_split_waiting') or {}
    if kind == 'command_lifecycle':
        wire_id = frame.get('command_uuid')
        if not isinstance(wire_id, str):
            return None
        item = items.get(wire_id) or next(
            (candidate for candidate in items.values() if candidate.get('wire_id') == wire_id), None)
        if not item or item.get('proc') is not proc:
            return None
        if frame.get('state') == 'queued':
            item['state'] = 'waiting'
        if item['state'] == 'picked_up' and frame.get('state') == 'cancelled':
            return None
        evidence = {'started': 'picked_up', 'completed': 'picked_up',
                    'cancelled': 'withdrawn'}.get(str(frame.get('state')))
        if evidence:
            return item['text'].message_id, evidence
    if kind == 'control_response':
        reply = frame.get('response') or {}
        result = reply.get('response') or {}
        if reply.get('subtype') != 'success' or result.get('cancelled') is not True:
            return None
        request_id = reply.get('request_id')
        if not isinstance(request_id, str):
            return None
        item = next((candidate for candidate in items.values()
                     if candidate.get('request') == request_id and candidate.get('proc') is proc), None)
        if (item and item['state'] != 'picked_up'
                and result.get('message_uuid', item['text'].message_id) in (
                    item['text'].message_id, item.get('wire_id', item['text'].message_id))):
            return item['text'].message_id, 'withdrawn'
    return None


def evidence(record: dict, proof: str) -> bool:
    if record['phase'] in ('withdrawing', 'unconfirmed', 'left'):
        record['proved_at'] = time.time()
        record['phase'] = proof if proof == 'picked_up' or record['phase'] != 'left' else 'left_withdrawn'
        return True
    return False


def wake(item: dict) -> threading.Event:
    return item.setdefault('event', threading.Event())

# Instrument the shared spawn boundary so a failure before Popen can be
# retried without treating an uncertain launch as a refusal.
_launch_attempt: ContextVar[dict | None] = ContextVar('split_send_launch', default=None)


@contextmanager
def observe_launch(child: str):
    attempt = {'child': child, 'entered': False, 'refused': False}
    token = _launch_attempt.set(attempt)
    try:
        yield attempt
    finally:
        _launch_attempt.reset(token)


def watch_spawn(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        attempt = _launch_attempt.get()
        if attempt is None or attempt['child'] != kwargs.get('session_id'):
            return fn(*args, **kwargs)
        attempt['entered'] = True
        try:
            return fn(*args, **kwargs)
        except OSError as exc:
            attempt['refused'] = not getattr(exc, '_mc_launch_ambiguous', False)
            raise
    return wrapped
