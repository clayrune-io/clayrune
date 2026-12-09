"""The campaign drawer as a place of the one Desk conversation
(`static/js/desk-v1-agent-place-campaign.js`).

The drawer is where the campaign's own chat box was, and that box could save the
agent's account recommendation (`how.suggested.where`). Every other screen gives
account advice in the reply only (Calendar Home's rule), so the page marks a turn
typed over the drawer and only that turn keeps `where`. It is still a suggestion:
nothing about the campaign's accounts changes."""
from __future__ import annotations

from mc.desk_pieces import PieceError
from mc.desk_place_turn import PlaceTurn


class _Drawer(PlaceTurn):
    saves_where = True
    # The base prompt tells the model to leave account advice in the reply; here it
    # may also return it, or the saved recommendation can never be replaced.
    instruction = ('\nThis is the campaign drawer, which overrides the line above about account recommendations: '
                   'when the user asks which account to use, or agrees to one, set "suggest" to '
                   '{"where": [{"channel_id": "<account id>"}]} with one account id exactly as listed, '
                   'and say why in the reply. That replaces the saved recommendation; it changes no account on the campaign.')


def claims(raw) -> bool:
    return isinstance(raw, dict) and raw.get('drawer') is not None


def open_turn(store: dict, project: dict, agent_ref: str, camp: dict | None, raw: dict, context,
              message, place: dict) -> PlaceTurn:
    if raw.get('drawer') is not True or place['surface'] != 'campaign' or camp is None or place['piece_id']:
        raise PieceError('place.drawer is only for the campaign drawer', 400)
    if context is not None:
        raise PieceError('this screen sends no context with a message', 400)
    place['drawer'] = True
    return _Drawer()
