"""The colour a person gives a campaign label.

Stored as a NAME, never a hex value: what the name looks like belongs to the
page (static/js/desk-v1-campaign-palette.js, whose list must match this one;
tests/test_desk_campaign_color.py pins that). The field is optional. A campaign
without it keeps the colour the calendar derives from its id.

A colour is not a limit: it is not part of the approval bounds, so changing it
never asks for a re-approval.
"""
from __future__ import annotations

NAMES = ('red', 'orange', 'gold', 'olive', 'green', 'teal', 'blue', 'indigo', 'purple', 'pink')


def check(value: object) -> str | None:
    """`value` when it is a palette name or None ("no colour of its own");
    raises ValueError for anything else."""
    if value is None or (isinstance(value, str) and value in NAMES):
        return value
    raise ValueError(f'color must be one of: {", ".join(NAMES)}')


def settle(camp: dict) -> None:
    """A cleared colour leaves no key behind, like a campaign that never had one."""
    if camp.get('color') is None:
        camp.pop('color', None)
