"""Build project-disjoint masked cohorts and simulate the compose call budget offline."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from itertools import islice
from pathlib import Path

from mc.blueprints.project_routes import EXCLUDED_SIDECAR_SUFFIXES
from mc.codex_app_projects import AppProject, AppProjects
from mc.core import _log
from mc.project_compose_batches import plan_batches, units_for
from mc.project_compose_decisions import Proposal, apply_core, apply_temp
from mc.project_compose_grouping import Composition, Folders, chat_folder
from mc.project_compose_inventory import Inventory


def registered_projects(root: Path, apps: AppProjects) -> AppProjects:
    """Include registered Clayrune roots as truth sources, keeping the app ID for shared roots."""
    folders = Folders()
    claimed = {folders.describe(project.path).key for project in apps.local}
    projects = list(apps.local)
    for file in sorted(root.glob('*.json')):
        if file.name.endswith(EXCLUDED_SIDECAR_SUFFIXES):
            continue
        try:
            raw = json.loads(file.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            _log(f'[compose-accuracy] Could not read a registered project ({type(exc).__name__})', flush=True)
            continue
        if not isinstance(raw, dict):
            continue
        path = raw.get('project_path')
        if not isinstance(path, str):
            continue
        folder = folders.describe(path)
        if not folder.generic and folder.key not in claimed:
            projects.append(AppProject(str(raw.get('name') or folder.name), path, 0, f'clayrune:{file.stem}'))
    return replace(apps, local=projects)


def truth(history: Inventory, apps: AppProjects) -> dict[str, str]:
    """Prefer recorded assignments. Otherwise require an exact, unambiguous registered root."""
    folders = Folders()
    known = {project.project_id for project in apps.local if project.project_id}
    roots: dict[str, set[str]] = defaultdict(set)
    for project in apps.local:
        folder = folders.describe(project.path)
        if folder.key and not folder.generic and project.project_id:
            roots[folder.key].add(project.project_id)
    labels = {}
    for cid, chat in history.chats.items():
        if chat.engine == 'codex':
            explicit = apps.assignments.get(cid.removeprefix('codex:'))
            if explicit in known:
                labels[cid] = str(explicit)
                continue
        projects = roots.get(folders.describe(chat_folder(chat, blind=False)).key, set())
        if len(projects) == 1:
            labels[cid] = next(iter(projects))
    return labels


def _stable(key: str) -> bytes:
    return hashlib.sha256(f'compose-masked-v2:{key}'.encode()).digest()


def split(labels: dict[str, str], *, calibration_projects: frozenset[str] = frozenset()
          ) -> tuple[dict[str, str], dict[str, str]]:
    projects = sorted(set(labels.values()), key=_stable)
    holdout = set(projects[::2]) - calibration_projects
    return ({cid: pid for cid, pid in labels.items() if pid not in holdout},
            {cid: pid for cid, pid in labels.items() if pid in holdout})


def sample(history: Inventory, labels: dict[str, str]) -> tuple[dict[str, str], set[str]]:
    """Take up to 24 per project and engine, and mask a third with an anchor left behind.

    Only chats with typed text are masked. With its folder hidden, a chat without any
    has nothing left to identify it, and on real history it stays unsorted.
    """
    projects: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for cid, pid in labels.items():
        projects[pid][history.chats[cid].engine].append(cid)
    cohort, masked = {}, set()
    for pid, by_engine in projects.items():
        strata = [sorted(ids, key=_stable)[:24] for ids in by_engine.values()]
        ids = [cid for stratum in strata for cid in stratum]
        if len(ids) < 2:
            continue
        cohort.update(dict.fromkeys(ids, pid))
        readable = [[cid for cid in stratum if history.chats[cid].card.first] for stratum in strata]
        selected = {cid for stratum in readable for cid in stratum[:len(stratum) // 3]}
        masked.update(selected or sorted((cid for stratum in readable for cid in stratum), key=_stable)[:1])
    return cohort, masked


def mask(history: Inventory, apps: AppProjects, ids: set[str]) -> tuple[Inventory, AppProjects]:
    chats = history.chats.copy()
    for cid in ids:
        chat = chats[cid]
        card = chat.card
        paths = {value for value in (card.started, card.last_folder, chat.recorded_folder,
                                     card.remote, *card.paths) if len(value) >= 4}
        paths |= {value.replace('\\', '/') for value in paths}
        pattern = re.compile('|'.join(map(re.escape, sorted(paths, key=lambda value: (-len(value), value)))),
                             re.IGNORECASE) if paths else None

        def hide(text: str) -> str:
            return pattern.sub('[location hidden]', text) if pattern else text

        chats[cid] = replace(chat, recorded_folder='', card=replace(
            card, started='', last_folder='', paths=(), remote='', title=hide(card.title),
            first=tuple(map(hide, card.first)), last=tuple(map(hide, card.last))))
    assignments = {cid: pid for cid, pid in apps.assignments.items() if f'codex:{cid}' not in ids}
    return replace(history, chats=chats), replace(apps, assignments=assignments)


def plan_counts(history: Inventory, base: Composition) -> dict:
    report = {}
    for temp in (False, True):
        units = units_for(history, base, temp=temp)
        groups = sum(unit.group is not None for unit in units)
        report['temp' if temp else 'core'] = dict(
            units=len(units), projects=groups, chats_without_group=len(units) - groups,
            calls=sum(1 for _ in plan_batches(units, temp=temp)))
    return report


def reachable(history: Inventory, base: Composition, labels: dict[str, str],
              max_calls: int) -> tuple[Composition, dict[str, int]]:
    """Replay the permitted batches with an oracle that joins only pure, matching units."""
    result = deepcopy(base)
    calls = {}
    for temp in (False, True):
        units = units_for(history, result, temp=temp)
        pure = {}
        for num, unit in enumerate(units):
            known = {labels[cid] for cid in unit.chats if cid in labels}
            if len(known) == 1:
                pure[num], = known
        accepted = []
        for batch in islice(plan_batches(units, temp=temp), max_calls):
            matches: dict[str, list[int]] = defaultdict(list)
            for num in batch.units:
                if num in pure:
                    matches[pure[num]].append(num)
            proposals = []
            for pid, numbers in matches.items():
                if temp:
                    candidates = batch.anchors.intersection(numbers)
                    loose = [num for num in numbers if num not in batch.anchors]
                    if not candidates or not loose:
                        continue
                    anchor = max(candidates, key=lambda num: (len(units[num].chats), -num))
                    numbers = [anchor, *loose]
                else:
                    recorded = [num for num in numbers if (group := units[num].group) and group.reason == 'recorded']
                    numbers = [num for num in numbers if num not in recorded[1:]]
                    if len(numbers) == 1 and units[numbers[0]].group is not None:
                        continue
                proposals.append(Proposal(tuple(sorted(numbers)), pid, '', True))
            accepted.append((batch, proposals))
        (apply_temp if temp else apply_core)(result, units, accepted)
        calls['temp' if temp else 'core'] = len(accepted)
        max_calls -= len(accepted)
    result.validate(history)
    return result, calls


def cohort_counts(history: Inventory, labels: dict[str, str], masked: set[str]) -> dict:
    return dict(engines=Counter(history.chats[cid].engine for cid in labels), masked=len(masked),
                masked_engines=Counter(history.chats[cid].engine for cid in masked),
                without_typed_text=sum(not history.chats[cid].card.first for cid in labels))
