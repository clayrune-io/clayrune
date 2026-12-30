"""Plan compact overviews with full core pair coverage, followed by temp attachment."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Iterator

from mc.project_compose_grouping import Composition, Group
from mc.project_compose_inventory import Inventory

_PROJECT_ROWS = 256
_TEMP_ROWS = 128


@dataclass(frozen=True)
class Unit:
    chats: tuple[str, ...]
    group: Group | None


@dataclass(frozen=True)
class Batch:
    units: tuple[int, ...]
    anchors: frozenset[int] = frozenset()


def units_for(inventory: Inventory, composition: Composition, *, temp: bool = False) -> list[Unit]:
    return ([Unit(group.chats, group) for group in composition.groups]
            + [Unit((cid,), None) for cid, reason in sorted(composition.not_sorted.items())
               if inventory.chats[cid].card.first and (reason == 'temp_folder') == temp])


def representative(inventory: Inventory, unit: Unit) -> str:
    return max(unit.chats, key=lambda cid: (bool(inventory.chats[cid].card.first),
                                            inventory.chats[cid].card.last_date, cid))


def _shards(start: int, stop: int, size: int) -> Iterator[tuple[int, ...]]:
    for lower in range(start, stop, size):
        yield tuple(range(lower, min(lower + size, stop)))


def plan_batches(units: list[Unit], *, temp: bool = False) -> Iterator[Batch]:
    """Expose every core pair and every temp-to-project pair within its phase."""
    total = len(units)
    if temp:
        projects = sum(unit.group is not None for unit in units)
        for anchors in _shards(0, projects, _PROJECT_ROWS):
            for chats in _shards(projects, total, _TEMP_ROWS):
                yield Batch(anchors + chats, frozenset(anchors))
    elif total == 0:
        return
    elif total <= _PROJECT_ROWS:
        yield Batch(tuple(range(total)))
    else:
        for left, right in combinations(_shards(0, total, _PROJECT_ROWS // 2), 2):
            yield Batch(left + right)
