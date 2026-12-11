"""Does an inbox-delivered wake re-arm the woken session's spawner callback?

`_process_inbox_locked` hands a delegation inbox row (a finished child's
report, or a finished background job -- `_job_on_complete`) to its parent
session through `agent_followup`. That endpoint treats a send with no explicit
`notify_session` as a HUMAN follow-up (MC-970): it starts the turn human-owned
and leaves the spawner latch (`_notify_session_sent`) alone.

For an inbox wake that is wrong. The wake is the agent's own work resuming, not
Ron typing. Measured 2026-12-11, child Tilda 7a81d656d053 (spawner 8c446066bcce):
turn 2 ended "I'll be woken when the job finishes" and sent its callback; the job
finished, the wake turn ran, ended with commit 8350beee -- and the log read
`callback suppressed ... spawner latch _notify_session_sent already set for
turn 3`. The real final answer never reached the spawner.

`should_rearm` answers one question: is this inbox wake the continuation of a
SPAWNER-owned chain whose spawner has not already been told it by the sender?
Pure function of the session dict and the sender id, so it is unit-testable
without Flask. The caller does the actual re-arm
(`_rearm_notify_for_new_turn`) and keeps every other wake exactly as before.

Stays silent (False) when:
  - the chain is human-owned (`_turn_owner == 'human'`, MC-970): Ron's work is
    not announced to the spawner as '[dispatched agent finished]';
  - the session has no spawner of its own, or the spawner is itself;
  - the sender IS the spawner (`_callback_echoes_to_sender`, backlog 95592335):
    re-arming would bounce the callback straight back and ping-pong forever.
"""
from __future__ import annotations

from typing import Any, Mapping

# Set on the Flask environ by `_process_inbox_locked` for the one request it
# makes into `agent_followup`; value is the sender session id (may be a
# `job:<id>` event prefix when no child session sent it).
ENVIRON_KEY = 'clayrune.delegation_wake'

_OWNER_HUMAN = 'human'


def should_rearm(session: Mapping[str, Any], sender: "str | None") -> bool:
    """True when the inbox wake must re-arm `session`'s spawner callback."""
    spawner = (session.get('_notify_session') or '').strip()
    if not spawner or spawner == session.get('session_id'):
        return False
    # A session with a spawner and no owner key is spawner-owned: the field is
    # only ever set by dispatch, an explicit notify_session or a carry_notify
    # revive, all agent-authorized (see agent_routes._TURN_OWNER_KEY).
    if session.get('_turn_owner') == _OWNER_HUMAN:
        return False
    if (sender or '').strip() == spawner:
        return False
    return True
