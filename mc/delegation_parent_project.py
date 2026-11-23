"""Which project a child's completion callback is delivered under.

A delivery row's `project_id` is the CHILD's project (`_notify_agent_spawner`
enqueues with `session['project_id']`). `_process_inbox_locked` used to take it
for the PARENT's project too, so a callback to a parent living in another
project (a session in project A dispatching into project B) hit the
`parent.project_id != row.project_id` guard and was parked `blocked` with
"parent identity/privacy state changed" -- terminal, no retry, nothing shown to
the parent (measured 2026-11-20: Tobin 8b7efddb0940 in mission_control, parent
Dave 806a6d997103 in clayrune_website; durable inbox row blocked at 10:22:30Z).

That guard is also the only thing stopping a dispatch from naming an arbitrary
foreign session in `notify_session` and having the child's text submitted to it
as a prompt. So the project is resolved to the parent's own only when the
parent is PROVABLY the one that dispatched the child: the child's immutable
spawner-of-record (`_spawned_by` live, `dispatched_by_session_id` in the log).
That value comes from the OS-attributed caller, never from the request body
(`mc.dispatch_lineage.spawner_of_record`). Anything else resolves to the row's
own project, where the existing guard blocks exactly as before.

Leaf module: no Flask, no agent_routes import; the caller injects the lookups.
"""
from typing import Any, Callable, Mapping


def child_session_id(row: Mapping[str, Any], payload: Mapping[str, Any]) -> str:
    """The child a delivery row reports, as `_process_inbox_locked` derives it."""
    return (payload.get('child_session_id')
            or str(row.get('event_id', '')).rsplit(':turn:', 1)[0])


def delivery_project(row: Mapping[str, Any], payload: Mapping[str, Any],
                     sessions: Mapping[str, Any],
                     spawner_of_record: Callable[[str, str], str],
                     durable_parent_project: Callable[[str, str], str] = lambda *_: '') -> str:
    """Project to run the parent handoff under (its manager lock and its
    followup route).

    `spawner_of_record(child_sid, child_project)` returns the child's immutable
    dispatcher ('' when unknown). It is consulted when a LIVE parent sits in a
    different project than the row, and when a parent that is not in memory
    might be revived from another project's log.

    A parent not in memory keeps the row's project unless it is provably the
    child's spawner AND `durable_parent_project(parent_sid, home)` names the
    one other project whose agent log holds it. After a restart every
    cross-project parent is out of memory, so the revive ran under the child's
    project, found no log row there and parked `no durable identity record`
    (2026-11-23). '' from either lookup keeps the row's project."""
    home = row['project_id']
    parent_sid = row['parent_session_id']
    parent = sessions.get(parent_sid)
    if parent is None:
        spawner = spawner_of_record(child_session_id(row, payload), home)
        if not spawner or spawner != parent_sid:
            return home
        return durable_parent_project(parent_sid, home) or home
    parent_project = parent.get('project_id') or home
    if parent_project == home:
        return home
    spawner = spawner_of_record(child_session_id(row, payload), home)
    return parent_project if spawner and spawner == parent_sid else home
