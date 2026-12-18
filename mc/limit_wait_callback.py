"""Tell a dispatched agent's spawner that the child is waiting for a usage reset.

A parked child (`waiting_for_reset`, mc/limit_resume.py) resumes by itself, so
its "[dispatched agent finished]" callback is held until the resumed run ends.
The wait has no cap: a weekly limit can hold it for days, and the spawner heard
nothing at all in that time.

This builds a DISTINCT callback ("[dispatched agent is waiting for a usage
limit]") on the same durable outbox, like mc/question_callback.py. It never
touches `_notify_session_sent`, so the real answer still arrives.

One message per WAIT, not per park: an automatic retry that meets the same limit
again re-parks the child, and stays quiet. What was already told is kept on the
durable wait row (`told_resets_at`), because the session dict is rebuilt after a
restart and every resume allocates a new delegation turn.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from mc import limit_resume as policy
from mc.callback_shape import task_line
from mc.core import _log
from mc.delegation_delivery import callback_payload, event_id_for_turn
from mc.desk_dispatch_owner import is_desk_sink
from mc.question_callback import spawner_of

# Fixed for the same reason as question_callback.PAUSED_STATUS: the payload of
# an event id must be byte-identical on every attempt.
WAITING_STATUS = 'waiting_for_reset'

# A provider may restate the same reset a little differently. A later limit (the
# next 5-hour window, or a weekly one behind it) is hours away, never minutes.
SAME_WAIT_SLACK = timedelta(minutes=10)


def wait_event_id(child_sid: str, turn: int, resets_at: datetime) -> str:
    """Distinct from the finished event, and still splittable on ':turn:'."""
    return f"{event_id_for_turn(child_sid, turn)}:limit:{int(resets_at.timestamp())}"


def already_told(row: dict) -> bool:
    """True when the spawner was told of a reset this wait does not outlast."""
    told, due = (policy.reset_time(row.get(key)) for key in ('told_resets_at', 'resets_at'))
    return told is not None and due is not None and due <= told + SAME_WAIT_SLACK


def _stamp(when: datetime | None) -> str:
    return when.strftime('%Y-%m-%d %H:%M UTC') if when else 'an unknown time'


def wait_payload(child: dict, row: dict, event_id: str) -> dict:
    """Same shape as `callback_payload`; the summary says what it waits for."""
    provider = child.get('provider') or 'claude'
    resets = _stamp(policy.reset_time(row.get('resets_at')))
    resumes = _stamp(policy.reset_time(row.get('resume_at')))
    payload = callback_payload(
        child, f"Waiting for the {provider} usage limit, which resets {resets}.", event_id)
    payload['status'] = WAITING_STATUS
    payload['message'] = (
        f"[dispatched agent is waiting for a usage limit] {payload['who']} (session "
        f"{child.get('session_id', '')[:12]}) ran out of its {provider} allowance. "
        f"It has NOT finished.\n\n"
        f"{task_line(child)}\n\n"
        f"The limit resets {resets}. The agent continues the same task by itself "
        f"after {resumes}, unless the scheduler is paused, and its answer still "
        f"arrives as the normal [dispatched agent finished] callback. Nothing is "
        f"needed from you: do not re-dispatch the task or message the agent to "
        f"wake it. You get this message once per wait. If the automatic restart "
        f"itself fails, the agent's chat asks for a manual continue and no "
        f"callback is sent until someone does.")
    return payload


def notify_spawner_of_wait(session: dict, store: Any) -> bool:
    """Enqueue the callback for a parked session, once per wait.

    Returns True only when a new message was committed. Never raises: this runs
    on the completion path. A failed enqueue leaves the row unmarked, and the
    scheduler tick tries again. Does nothing without a spawner or a delivery
    store, for a Desk sink, for a turn whose callback is already spent, or for
    a claim that is being submitted or reviewed (not a wait)."""
    try:
        parent = spawner_of(session)
        waits = policy.store()
        if (not parent or is_desk_sink(parent) or session.get('_notify_session_sent')
                or store is None or waits is None):
            return False
        sid, pid = session.get('session_id', ''), session.get('project_id', '')
        row = waits.get(sid)
        due = policy.reset_time((row or {}).get('resets_at'))
        if not row or row['phase'] != 'waiting' or due is None or already_told(row):
            return False
        event_id = wait_event_id(sid, int(session.get('_delegation_turn', 1)), due)
        committed = False
        # Already committed: a crash fell between the enqueue and the mark below.
        if store.committed_payload(event_id, pid, parent) is None:
            payload = wait_payload(session, row, event_id)
            store.record_completion_source(event_id, pid, parent, payload)
            committed = store.enqueue(event_id, pid, parent, payload)
        waits.mark_told(sid, row['resets_at'])
        return committed
    except Exception as exc:
        _log(f"[delegation-delivery] usage-limit wait callback failed for "
             f"{session.get('session_id', '')}: {exc}", flush=True)
        return False
