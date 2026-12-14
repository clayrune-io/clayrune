"""What one Desk screen may add to a single turn of the one Desk conversation.

`desk_chat_reply.run_reply` calls these hooks; this base does what a turn with
no screen extension does. A screen's own handler subclasses it
(`desk_agent_place_story.py`) and is registered in `desk_agent_places.py`."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from mc import desk_campaign_engine as _campaign_engine

# Page fields from `finish` that stay saved on the agent's turn: what waits there
# for the person's click (a proposed text, an instruction to send), and what
# became of a change (`desk_agent_turn_outcome`).
KEPT_FIELDS = ('proposal', 'revise', 'outcome', 'acts')

# Everything a reply object can ask for beyond its prose. A screen names the ones it
# takes (`PlaceTurn.operations`); the rest are removed before anything is written.
OPERATIONS = {'suggest': 'campaign suggestions', 'edit': 'a post text edit', 'change': 'a storyboard change',
              'proposal': 'a draft proposal', 'revise': 'an instruction for the writer', 'act': 'an action on a post',
              'render_pick': 'a render model change'}


class PlaceTurn:
    instruction = ''   # appended to the system prompt of this call
    operations: tuple = ('suggest', 'edit')
    saves_where = False   # may a `suggest` replace the saved account recommendation

    def allow(self, data: dict) -> tuple[dict, str]:
        """The answer with only this screen's operations in it, and a sentence naming
        what was taken out ('' when nothing was)."""
        extra = [label for key, label in OPERATIONS.items() if key not in self.operations and data.get(key)]
        kept = {k: v for k, v in data.items() if k not in OPERATIONS or k in self.operations}
        return kept, (f'Not done from this screen: {", ".join(extra)}.' if extra else '')

    def attached(self, files: list[dict]) -> None:
        """The files this message carries (`desk_agent_attachments.validate` rows),
        before `call`. A screen that does nothing with them ignores them."""

    def dispatch_owner(self, owner, standalone):
        """Who may hand work on from this turn: `owner` is what an ordinary turn
        gets (None: nobody), `standalone` the owner for work with no campaign."""
        return owner

    def engine(self, camp, project, rec, default_engine):
        """(engine, effort) for the call."""
        return _campaign_engine.apply(camp, project, rec, default_engine)

    @contextmanager
    def call(self, payload: dict, engine, project: dict) -> Iterator[tuple[str, dict]]:
        """Held around the model call. Yields (more instruction, more call arguments)
        and may add data to `payload`."""
        yield '', {}

    def act(self, data: dict, project: dict, place: dict | None, payload: dict) -> dict | None:
        """Carry out the actions the answer asked for (after `allow`) and return the
        record to keep on the turn as `acts`, or None. A screen with none does nothing."""
        return None

    def finish(self, data: dict, reply: str) -> tuple[str, dict]:
        """The reply to keep and any extra fields for the page, from the parsed answer."""
        return reply, {}
