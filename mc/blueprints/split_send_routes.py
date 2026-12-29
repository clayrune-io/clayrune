"""Human-only routes and agent integration for splitting waiting messages."""

from __future__ import annotations

import os
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

from mc import mid_turn_send, midturn_rollover, off_record, split_send as split
from mc.blueprints import split_send_read_routes
from mc.core import _log
from mc.human_only_gate import human_only, refuse_non_human_reader
from mc.midturn_rollover import withdraw_user_message

bp = Blueprint('split_send', __name__)


def _agent():
    from mc.blueprints import agent_routes
    return agent_routes


def _store() -> split.Store:
    return split.Store(Path(_agent().DATA_DIR).parent / 'split-sends')


def track(session: dict, message: str, route: str, content: str = '') -> str:
    if (not split.eligible(session, route) or not request.environ.get('clayrune.human_continuation')
            or request.get_json().get('notify_session') or request.get_json().get('incognito')):
        return message
    return split.track(session, message, route, content)


def submit_steer(project: dict, session: dict, message: split.WaitingMessage, data: dict) -> dict:
    ar = _agent()
    content = ar._clock_wrap(project, session, ar._apply_mobile_brief(message, data), message)
    session['_split_waiting'][message.message_id]['content'] = content
    midturn_rollover.note_user_message(session, message, mid_turn=True)
    return mid_turn_send.steer_live(
        session, content=content, write=ar._bounded_stdin_write,
        owner=(ar._TURN_OWNER_KEY, ar._OWNER_HUMAN), message_id=message.message_id)


def write_cancel(session: dict, item: dict, wire_id: str) -> None:
    _agent()._bounded_stdin_write(item['proc'], split.cancel_packet(wire_id, item['request']),
                                 lock=session.get('stdin_lock'), context='split-send-cancel',
                                 kill_on_timeout=False)


def observe(session: dict, proc, frame: dict) -> None:
    if frame.get('type') not in ('command_lifecycle', 'control_response', 'system'):
        return
    if frame.get('type') == 'system' and frame.get('subtype') != 'init':
        return
    project = session['project_id']
    with _agent().get_manager(project).lock:
        outcome = split.flow_event(session, proc, frame)
        if not outcome:
            if frame.get('type') in ('command_lifecycle', 'control_response'):
                _observe_recovered(session, frame)
            return
        message_id, proof = outcome
        item = session['_split_waiting'][message_id]
        if proof == 'withdrawn':
            withdraw_user_message(session, message_id)
        item['state'] = proof
        if item.get('roll_request'):
            split.wake(item).set()
            return
        if item.get('request') or item.get('wire_id'):
            try:
                store = _store()
                record = store.get(project, message_id)
                if record and record['phase'] == 'replaying' and proof == 'picked_up':
                    record['phase'] = 'picked_up'
                    store.save(project, record)
                elif record and split.evidence(record, proof):
                    store.save(project, record)
            except OSError as exc:
                _log(f'[split-send] could not save {proof} for {message_id}: {exc}')
                return
            split.wake(item).set()
        elif proof == 'picked_up':
            session['_split_waiting'].pop(message_id, None)


def _observe_recovered(session: dict, frame: dict) -> None:
    native_id = session.get('claude_session_id')
    if not native_id:
        return
    if frame['type'] == 'command_lifecycle':
        proof = {'started': 'picked_up', 'completed': 'picked_up',
                 'cancelled': 'withdrawn'}.get(str(frame.get('state')))
        wire_id = frame.get('command_uuid')
        request_id = None
    else:
        reply = frame.get('response') or {}
        result = reply.get('response') or {}
        if reply.get('subtype') != 'success' or result.get('cancelled') is not True:
            return
        proof, wire_id, request_id = 'withdrawn', result.get('message_uuid'), reply.get('request_id')
    if not proof or not isinstance(wire_id, str):
        return
    store = _store()
    project = session['project_id']
    try:
        # The original transport UUID is normally the logical message ID.
        record = store.get(project, wire_id)
        if (record and record['parent'] == session['session_id']
                and record.get('native_id') == native_id
                and record.get('wire_id') == wire_id
                and (request_id is None or record['request'] == request_id)
                and split.evidence(record, proof)):
            store.save(project, record)
    except (OSError, ValueError) as exc:
        _log(f'[split-send] could not recover evidence for {wire_id}: {exc}')


def _launch(project: str, record: dict) -> None:
    ar = _agent()
    path = _store()
    character = record.get('character') or {}
    ref = f"{character['scope']}:{character['name']}" if character.get('scope') and character.get('name') else ''
    task = record['text']
    context = (f"Moved from chat {record['parent']} in this project. "
               f"That chat was working on:\n{record['parent_task']}")
    # The note is contextual history. The actual message and attachment
    # references are unchanged and shown verbatim in the new chat.
    with split.observe_launch(record['child']) as attempt:
        try:
            child = ar._dispatch_agent_internal(
                project, f"{context}\n\nMessage from the user:\n{task}", display_task=task,
                reuse_session_id=record['child'], provider_override=record['provider'],
                model_override=record['model'], effort_override=record['effort'],
                character=ref, strict_character=True, notify_session=record['parent'],
                source=split.SOURCE, trigger_type='manual', trigger_id=record['id'],
                session_metadata={'_turn_owner': ar._OWNER_HUMAN})
            if child != record['child']:
                raise RuntimeError('split child did not retain its reserved identity')
            phase = 'moved'
        except Exception as exc:
            _log(f"[split-send] child launch {record['child']} failed: {exc}")
            if attempt['entered'] and not attempt['refused']:
                phase = 'launch_unknown'
            else:
                phase = 'retry' if record.get('confirmed') else 'unconfirmed'
    with ar.get_manager(project).lock:
        current = path.get(project, record['id'])
        if current and current['phase'] == 'launching':
            current['phase'] = phase
            path.save(project, current)


def _reserve_launch(store: split.Store, project: str, record: dict) -> None:
    record.update(confirmed=record['phase'] != 'unconfirmed',
                  phase='launching', server_pid=os.getpid(), until=time.time() + 90)
    store.save(project, record)


def _view(project: str, parent: str) -> dict:
    ar = _agent()
    session = ar.agent_sessions.get(parent) or {}
    if session.get('incognito'):
        return {'items': [], 'parent': ''}
    items = ({key: {'id': key, 'phase': 'waiting'} for key, item in
              (session.get('_split_waiting') or {}).items() if split.waiting(session, item)}
             if session.get('project_id') == project else {})
    from_parent = ''
    for record in _store().records(project):
        if record['parent'] == parent:
            item = (session.get('_split_waiting') or {}).get(str(record['id']))
            if record['phase'] in ('rolling', 'parked', 'replaying') and item:
                if item.get('roll_request') and session.get('_split_rolling'):
                    items.pop(record['id'], None)
                elif record['phase'] == 'rolling':
                    items[record['id']] = split.public(record)
                elif record['phase'] == 'replaying' and item['state'] == 'sent':
                    if time.time() >= record['until']:
                        items[record['id']] = split.public(record)
                    else:
                        items[record['id']] = dict(split.public(record), phase='withdrawing')
            else:
                items[record['id']] = split.public(record)
        if record['child'] == parent and record['phase'] in ('moved', 'launching', 'launch_unknown'):
            from_parent = record['parent']
    for item in items.values():
        if item.get('child'):
            item['child_live'] = item['child'] in ar.agent_sessions
    return {'items': list(items.values()), 'parent': from_parent,
            'parent_live': bool(from_parent and from_parent in ar.agent_sessions)}


@bp.get('/api/project/<project>/agent/split-send/<parent>')
def split_state(project: str, parent: str):
    if refusal := refuse_non_human_reader('view waiting message handoffs'):
        return refusal
    return _state_response(project, parent)


def _state_response(project: str, parent: str):
    with _agent().get_manager(project).lock:
        return jsonify(_view(project, parent))


split_send_read_routes.register(bp, _state_response)


@bp.post('/api/project/<project>/agent/split-send/<parent>')
@human_only('move a waiting message')
def split_action(project: str, parent: str):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error='Invalid waiting message.'), 400
    message_id = data.get('id')
    action = data.get('action', 'move')
    if not isinstance(message_id, str) or not split.IDS.fullmatch(message_id):
        return jsonify(error='Invalid waiting message.'), 400
    ar = _agent()
    store = _store()
    manager = ar.get_manager(project)
    item = None
    privacy = off_record.snapshot()
    if privacy is None or parent in privacy:
        return jsonify(error='This chat is off the record or its privacy status is unavailable.'), 409
    with manager.lock:
        record = store.get(project, message_id)
        if record and record['phase'] in ('parked', 'replaying'):
            live = ar.agent_sessions.get(parent) or {}
            live_item = (live.get('_split_waiting') or {}).get(message_id)
            if live.get('project_id') == project and live_item and split.waiting(live, live_item):
                record = None
        if record:
            if record['parent'] != parent:
                return jsonify(error='Waiting message not found.'), 404
            phase = split.public(record)['phase']
            if record['phase'] == 'rolling' and (ar.agent_sessions.get(parent) or {}).get('_split_rolling'):
                return jsonify(id=message_id, phase='withdrawing')
            if record['phase'] == 'replaying' and time.time() < record['until'] and parent in ar.agent_sessions:
                return jsonify(id=message_id, phase='withdrawing')
            if action == 'leave' and phase == 'unconfirmed':
                record['phase'] = 'left'
                store.save(project, record)
                return jsonify(split.public(record))
            if not ((action == 'anyway' and phase == 'unconfirmed')
                    or (action == 'retry' and phase in ('withdrawn', 'retry', 'left_withdrawn'))):
                return jsonify(split.public(record))
            record['phase'] = phase
            _reserve_launch(store, project, record)
        else:
            session = ar.agent_sessions.get(parent) or {}
            found = (session.get('_split_waiting') or {}).get(message_id)
            if action != 'move' or session.get('project_id') != project or session.get('incognito') or not found:
                return jsonify(id=message_id, phase='picked_up')
            if not split.waiting(session, found):
                return jsonify(id=message_id, phase='picked_up')
            record = split.record_for(session, message_id, found, ar._continuation_effort(session))
            if found['route'] == 'queue' or found['state'] == 'parked':
                record['phase'] = 'withdrawn'
                store.save(project, record)
                index = split.queue_index(session, found['text'])
                if index is not None:
                    session['pending_followups'].pop(index)
                withdraw_user_message(session, message_id)
                session['_split_waiting'].pop(message_id)
                _reserve_launch(store, project, record)
            else:
                store.save(project, record)
                found['request'] = record['request']
                item = found

    if item:
        write_cancel(session, item, item.get('wire_id', message_id))
        split.wake(item).wait(split.TIMEOUT)
        with manager.lock:
            record = store.get(project, message_id)
            if record is None:
                return jsonify(error='The saved handoff could not be read.'), 503
            if record['phase'] == 'withdrawing':
                record['phase'] = 'unconfirmed'
                store.save(project, record)
                return jsonify(split.public(record))
            if record['phase'] != 'withdrawn':
                return jsonify(split.public(record))
            if record['proved_at'] >= record['until']:
                return jsonify(split.public(record))
            _reserve_launch(store, project, record)
    _launch(project, record)
    return jsonify(split.public(store.get(project, message_id) or record))


def returned(project: str, child: dict) -> None:
    if child.get('source') != split.SOURCE:
        return
    store = _store()
    message_id = child.get('trigger_id', '')
    with _agent().get_manager(project).lock:
        try:
            record = store.get(project, message_id)
            if record and record['child'] == child.get('session_id'):
                record.update(phase='moved', returned=True)
                store.save(project, record)
        except (OSError, ValueError) as exc:
            _log(f'[split-send] could not mark {message_id} returned: {exc}')


def returned_ids(project: str) -> set[str]:
    try:
        return {record['child'] for record in _store().records(project) if record.get('returned')}
    except (OSError, ValueError) as exc:
        _log(f'[split-send] returned chat lookup failed: {exc}')
        return set()
