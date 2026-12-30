"""Find plausible cross-folder comparisons before spending model context."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import PurePosixPath
from typing import Iterator

from mc.project_compose_grouping import Composition, Group
from mc.project_compose_inventory import Chat, Inventory

_WORDS = re.compile(r'[a-z][a-z0-9]{3,}')
_COMMON = frozenset('''about also back been before being build change check could does doing done file files
    first folder from have help here just know like look make messages model more need only other path please
    project projects read really same should some test tests text than that them then there these they thing
    this time today update used user using want were what when where which will with work working would'''.split())
_MAX_POSTINGS = 24
_MAX_BATCH = 12
_MAX_NEIGHBORS = 5


@dataclass(frozen=True)
class Unit:
    chats: tuple[str, ...]
    group: Group | None


@dataclass(frozen=True)
class Batch:
    units: tuple[int, ...]
    examples: dict[int, tuple[str, ...]]
    edges: frozenset[tuple[int, int]]


def units_for(inventory: Inventory, composition: Composition) -> list[Unit]:
    return ([Unit(group.chats, group) for group in composition.groups]
            + [Unit((cid,), None) for cid in sorted(composition.not_sorted)
               if inventory.chats[cid].card.first])


def _terms(value: str) -> set[str]:
    return set(_WORDS.findall(value.lower())) - _COMMON


def _features(chat: Chat) -> Iterator[tuple[str, int]]:
    card = chat.card
    yield from ((term, 1) for term in sorted(_terms(' '.join((card.title, *card.first, *card.last)))))
    folder = PurePosixPath(card.started.replace('\\', '/')).name
    yield from ((term, 2) for term in sorted(_terms(folder)))
    for path in card.paths:
        name = PurePosixPath(path.replace('\\', '/')).name.lower()
        if _terms(name):
            yield f'file:{name}', 4
    if card.remote:
        yield f'remote:{card.remote.removesuffix(".git").lower()}', 12


def plan_batches(inventory: Inventory, units: list[Unit]) -> Iterator[Batch]:
    """Use rare shared evidence and overlapping neighborhoods, independent of time cuts."""
    index: dict[str, dict[int, tuple[int, str]]] = {}
    for num, unit in enumerate(units):
        for cid in unit.chats:
            for feature, weight in _features(inventory.chats[cid]):
                postings = index.setdefault(feature, {})
                if len(postings) > _MAX_POSTINGS:
                    continue
                if num not in postings or postings[num][0] < weight:
                    postings[num] = (weight, cid)

    scores: dict[tuple[int, int], int] = defaultdict(int)
    examples: dict[tuple[int, int], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for postings in index.values():
        if not 2 <= len(postings) <= _MAX_POSTINGS:
            continue
        for a, b in combinations(postings, 2):
            ga, gb = units[a].group, units[b].group
            if ga is not None and gb is not None and ga.reason == gb.reason == 'recorded':
                continue
            wa, ca = postings[a]
            wb, cb = postings[b]
            score = wa + wb if len(postings) < 8 else max(wa, wb)
            scores[a, b] += score
            examples[a, b][ca] += score
            examples[a, b][cb] += score

    ranked = sorted((edge for edge, score in scores.items() if score >= 8),
                    key=lambda edge: (-scores[edge], edge))
    neighbors: dict[int, list[int]] = defaultdict(list)
    for a, b in ranked:
        if len(neighbors[a]) < _MAX_NEIGHBORS:
            neighbors[a].append(b)
        if len(neighbors[b]) < _MAX_NEIGHBORS:
            neighbors[b].append(a)
    covered: set[tuple[int, int]] = set()
    for a, b in ranked:
        if (a, b) in covered or (b not in neighbors[a] and a not in neighbors[b]):
            continue
        members = tuple(sorted(dict.fromkeys((a, b, *neighbors[a], *neighbors[b]))))[:_MAX_BATCH]
        edges = frozenset(edge for edge in combinations(members, 2) if scores.get(edge, 0) >= 8)
        covered.update(edges)
        chosen = {}
        for num in members:
            ids = set(units[num].chats)
            relevant: dict[str, int] = defaultdict(int)
            for edge in sorted(edges):
                if num in edge:
                    for cid, score in examples[edge].items():
                        if cid in ids:
                            relevant[cid] += score
            newest = max(ids, key=lambda cid: (inventory.chats[cid].card.last_date, cid))
            chosen[num] = tuple(dict.fromkeys((*sorted(relevant, key=lambda cid: (-relevant[cid], cid))[:2], newest)))[:2]
        yield Batch(members, chosen, edges)
