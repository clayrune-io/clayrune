"""What one Desk screen may add to a single turn of the one Desk conversation.

`desk_chat_reply.run_reply` calls these hooks; this base does what a turn with
no screen extension does. A screen's own handler subclasses it
(`desk_agent_place_story.py`) and is registered in `desk_agent_places.py`."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from mc import desk_campaign_engine as _campaign_engine

# Page fields from `finish` that stay saved on the agent's turn, because they wait
# there for the person's click (a proposed text, an instruction to send).
KEPT_FIELDS = ('proposal', 'revise')


class PlaceTurn:
    instruction = ''   # appended to the system prompt of this call

    def dispatch_owner(self, owner):
        """Who may hand work on from this turn: `owner` is what an ordinary turn
        gets (None: nobody)."""
        return owner

    def engine(self, camp, project, rec, default_engine):
        """(engine, effort) for the call."""
        return _campaign_engine.apply(camp, project, rec, default_engine)

    @contextmanager
    def call(self, payload: dict, engine, project: dict) -> Iterator[tuple[str, dict]]:
        """Held around the model call. Yields (more instruction, more call arguments)
        and may add data to `payload`."""
        yield '', {}

    def finish(self, data: dict, reply: str) -> tuple[str, dict]:
        """The reply to keep and any extra fields for the page, from the parsed answer."""
        return reply, {}
