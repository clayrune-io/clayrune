"""Room in a listing record is kept for people (MC-1151 security review).

The record of one campaign's listings has a hard size limit
(`MAX_RECORD_BYTES`), past which nothing can be saved. Three writes are open to
agents: open a listing, prepare a draft and check one again. Each keeps what it
adds, so repeating them could fill the record and leave the owner unable to
save. Those writes stop for a caller who is not a person once the record on
disk reaches `AGENT_RECORD_BYTES`. A person keeps the whole limit. Nothing is
deleted.

Who is a person is `mc.human_only_gate.refuse_non_human`'s answer, not a check
of this module's own.
"""
from __future__ import annotations

from functools import wraps
from typing import Callable

from mc import desk_agent_schema as S
from mc.desk_agent_listing_actions import Refused
from mc.desk_agent_store import AgentChannelStore
from mc.human_only_gate import refuse_non_human

MESSAGE = ('This campaign\'s listing record is too large for agents and automated callers '
           'to add to. Nothing was saved. A person at the Clayrune dashboard can still '
           'continue.')


def leave_room_for_people(store: Callable[[], AgentChannelStore]):
    """Decorator for a view taking `(project_id, campaign_id, ...)`. It belongs
    inside the route's error handling: it raises `Refused` and store errors."""
    def deco(fn):
        @wraps(fn)
        def wrapped(project_id: str, campaign_id: str, *args, **kwargs):
            if (refuse_non_human('add to a listing record this large') is not None
                    and store().record_bytes(project_id, campaign_id) >= S.AGENT_RECORD_BYTES):
                raise Refused('record_full_for_agents', MESSAGE, 409)
            return fn(project_id, campaign_id, *args, **kwargs)
        return wrapped
    return deco
