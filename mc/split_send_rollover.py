"""Transfer waiting Claude steers between the CLI processes of a rollover."""
from __future__ import annotations

import threading
import time
from uuid import uuid4

from mc import midturn_rollover, mid_turn_send, split_send as split
from mc.core import _log


def park_for_roll(ar, routes, session: dict, proc, roll) -> bool:
    project = session['project_id']
    manager = ar.get_manager(project)
    with manager.lock:
        if session.get('_split_rolling'):
            return True
        if any(item.get('request') and item['state'] in ('sent', 'waiting')
               for item in (session.get('_split_waiting') or {}).values()):
            # The handoff click owns the CLI request. Once the user has seen
            # the timeout, the draft rather than a rollover carry owns it.
            for key, item in list((session.get('_split_waiting') or {}).items()):
                if not item.get('request') or item['state'] not in ('sent', 'waiting'):
                    continue
                record = routes._store().get(project, key)
                if not record or split.public(record)['phase'] == 'withdrawing':
                    return True
                midturn_rollover.withdraw_user_message(session, key)
        candidates = [(key, item) for key, item in (session.get('_split_waiting') or {}).items()
                      if item['proc'] is proc and item['state'] in ('sent', 'waiting') and not item.get('request')]
        # App-owned queues can stay app-owned across this same process replacement.
        for key, item in (session.get('_split_waiting') or {}).items():
            if item['route'] == 'queue' and split.waiting(session, item):
                item['state'] = 'parked'
                midturn_rollover.withdraw_user_message(session, key)
        if not candidates:
            return False
        store = routes._store()
        for key, item in candidates:
            record = split.record_for(session, key, item, ar._continuation_effort(session))
            record['phase'] = 'rolling'
            store.save(project, record)
            item.update(request=record['request'], roll_request=True)
            split.wake(item).clear()
        session['_split_rolling'] = True

    def transfer():
        try:
            until = time.monotonic() + split.TIMEOUT
            for key, item in candidates:
                routes.write_cancel(session, item, item.get('wire_id', key))
            for _, item in candidates:
                split.wake(item).wait(max(0, until - time.monotonic()))
            with manager.lock:
                for key, item in candidates:
                    record = store.get(project, key)
                    proof = item['state']
                    if proof == 'withdrawn':
                        item['state'] = 'parked'
                        midturn_rollover.withdraw_user_message(session, key)
                    elif proof != 'picked_up':
                        midturn_rollover.withdraw_user_message(session, key)
                    item.pop('roll_request', None)
                    if record and record['phase'] == 'rolling':
                        record['phase'] = {'withdrawn': 'parked', 'picked_up': 'picked_up'}.get(proof, 'unconfirmed')
                        store.save(project, record)
                session.pop('_split_rolling', None)
            roll()
            if not session.get('_interrupting'):
                replay(ar, routes, session, proc)
        except Exception as exc:
            _log(f'[split-send] rollover transfer failed: {exc}')
            session.pop('_split_rolling', None)

    threading.Thread(target=transfer, daemon=True).start()
    return True


def replay(ar, routes, session: dict, proc) -> None:
    if session.get('proc') is not proc:
        return
    project = session['project_id']
    store = routes._store()
    with ar.get_manager(project).lock:
        for key, item in list((session.get('_split_waiting') or {}).items()):
            if item['state'] != 'parked':
                continue
            record = store.get(project, key)
            if record and record['phase'] != 'parked':
                continue
            if item['route'] == 'queue':
                queue = session.setdefault('pending_followups', [])
                if split.queue_index(session, item['text']) is None:
                    queue.append(item['text'])
                item['state'] = 'waiting'
                continue
            wire_id = str(uuid4())
            item.update(proc=proc, wire_id=wire_id, state='sent')
            item.pop('request', None)
            if record:
                record.update(phase='replaying', wire_id=wire_id, until=time.time() + split.TIMEOUT)
                store.save(project, record)
            midturn_rollover.note_user_message(session, item['text'], mid_turn=True)
            ack = ar._bounded_stdin_write(
                proc, mid_turn_send.build_steer_payload(item['content'], wire_id),
                lock=session.get('stdin_lock'), context='split-send-rollover',
                wait_for_ack=split.TIMEOUT)
            if ack and ack.get('ack') == 'failed':
                midturn_rollover.withdraw_user_message(session, key)
                item['state'] = 'parked'
                if record:
                    record['phase'] = 'parked'
                    store.save(project, record)
