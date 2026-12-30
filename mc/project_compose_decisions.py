"""Apply validated project suggestions, including agreements across batches."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from mc.project_compose_batches import Batch, Unit
from mc.project_compose_grouping import Composition, Group


@dataclass(frozen=True)
class Proposal:
    units: tuple[int, ...]
    name: str
    about: str
    high: bool


def _group(result: Composition, units: list[Unit], numbers: tuple[int, ...],
           name: str, about: str) -> None:
    chats = tuple(cid for num in numbers for cid in units[num].chats)
    old = {units[num].group for num in numbers}
    recorded = next((group for group in old if group and group.reason == 'recorded'), None)
    for cid in chats:
        result.not_sorted.pop(cid, None)
    result.groups = [group for group in result.groups if group not in old]
    result.groups.append(Group(chats, recorded.name if recorded else name, about, 'model'))


def _suggest(result: Composition, units: list[Unit], item: Proposal) -> None:
    if len(item.units) < 2:
        return
    suggestion = Group(tuple(cid for num in item.units for cid in units[num].chats),
                       item.name, item.about, 'possible')
    if all(group.chats != suggestion.chats for group in result.suggestions):
        result.suggestions.append(suggestion)


def apply_core(result: Composition, units: list[Unit], accepted: list[tuple[Batch, list[Proposal]]]) -> None:
    parents = list(range(len(units)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for _, proposals in accepted:
        for item in proposals:
            if item.high:
                for other in item.units[1:]:
                    parents[root(other)] = root(item.units[0])

    # A successful comparison can disagree with a proposed transitive merge.
    # Missing or failed comparisons supply no vote.
    conflicts: set[int] = set()
    proposals_at: dict[int, list[Proposal]] = defaultdict(list)
    for batch, proposals in accepted:
        labels = {num: item.units[0] for item in proposals if item.high for num in item.units}
        votes: dict[int, set[int]] = defaultdict(set)
        for num in batch.units:
            votes[root(num)].add(labels.get(num, num))
        conflicts.update(rep for rep, seen in votes.items() if len(seen) > 1)
        for item in proposals:
            if item.high:
                proposals_at[root(item.units[0])].append(item)
            else:
                _suggest(result, units, item)

    components: dict[int, list[int]] = defaultdict(list)
    for num in range(len(units)):
        components[root(num)].append(num)
    for rep, proposals in proposals_at.items():
        numbers = tuple(components[rep])
        recorded = sum(bool((group := units[num].group) and group.reason == 'recorded') for num in numbers)
        if rep in conflicts or recorded > 1:
            for item in proposals:
                _suggest(result, units, item)
        else:
            best = max(proposals, key=lambda item: len(item.units))
            _group(result, units, numbers, best.name, best.about)


def apply_temp(result: Composition, units: list[Unit], accepted: list[tuple[Batch, list[Proposal]]]) -> None:
    matches: dict[int, set[int]] = defaultdict(set)
    for batch, proposals in accepted:
        for item in proposals:
            if item.high:
                anchor, = batch.anchors.intersection(item.units)
                for num in item.units:
                    if num != anchor:
                        matches[num].add(anchor)
            else:
                _suggest(result, units, item)
    attached: dict[int, list[int]] = defaultdict(list)
    for num, anchors in matches.items():
        for anchor in sorted(anchors):
            group = units[anchor].group
            assert group is not None
            if len(anchors) == 1:
                attached[anchor].append(num)
            else:
                _suggest(result, units, Proposal((anchor, num), group.name, group.about, False))
    for anchor, chats in attached.items():
        group = units[anchor].group
        assert group is not None
        _group(result, units, (anchor, *sorted(chats)), group.name, group.about)
