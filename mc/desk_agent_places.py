"""The screens that give the one Desk conversation more to work with.

One module per screen; this file only lists them. A handler has `claims(raw_place)`
and `open(...) -> PlaceTurn`, and may add its own keys to the validated `place`
that is saved with the turns."""
from __future__ import annotations

from mc import desk_agent_place_article, desk_agent_place_campaign, desk_agent_place_review, desk_agent_place_story
from mc.desk_pieces import PieceError
from mc.desk_place_turn import PlaceTurn

HANDLERS = (desk_agent_place_story, desk_agent_place_article, desk_agent_place_review, desk_agent_place_campaign)


def open_turn(store: dict, project: dict, agent_ref: str, camp: dict | None, body: dict,
              place: dict) -> PlaceTurn | None:
    """The screen's extension of this turn, or None for an ordinary one. Raises
    PieceError before the model is called when what the page sent is not usable."""
    raw = body.get('place')
    context = body.get('context')
    for handler in HANDLERS:
        if handler.claims(raw):
            return handler.open_turn(store, project, agent_ref, camp, raw, context, body.get('message'), place)
    if context is not None:
        raise PieceError('this screen sends no context with a message', 400)
    return None


def check_handoff(store: dict, place: dict, project_id: str) -> None:
    """A hand-off with no campaign is checked by its screen again when the tool runs.
    Raises PieceError."""
    for handler in HANDLERS:
        if handler.claims(place) and hasattr(handler, 'check_handoff'):
            handler.check_handoff(store, place, project_id)
            return
    raise PieceError('this screen cannot hand work on without a campaign', 409)


def check_still_here(store: dict, place: dict, project_id: str) -> None:
    """A hand-off whose campaign is checked: the article or board it started from is
    still on this project. A screen with nothing of its own to move has no check."""
    for handler in HANDLERS:
        if handler.claims(place) and hasattr(handler, 'check_still_here'):
            handler.check_still_here(store, place, project_id)
            return
