#!/usr/bin/env python3
"""Score project composition using recorded Codex memberships kept out of its input."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import sys
import time
from collections import Counter
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mc import agent_runtime, secrets_store  # noqa: E402
from mc.codex_app_projects import AppProjects, read_app_projects  # noqa: E402
from mc.project_compose_cache import open_cache  # noqa: E402
from mc.project_compose_grouping import Composition, Folders, group_by_facts  # noqa: E402
from mc.project_compose_inventory import Inventory, ScanCancelled, ScanProgress, inventory  # noqa: E402
from mc.project_compose_model import refine  # noqa: E402
from mc.project_compose_redaction import excerpt  # noqa: E402


def truth(history: Inventory, apps: AppProjects) -> dict[str, str]:
    """Use explicit assignments first, then the app's current workspace and local roots."""
    folders = Folders()
    known = {project.project_id for project in apps.local if project.project_id}
    roots: dict[str, set[str]] = {}
    for project in apps.local:
        folder = folders.describe(project.path)
        if folder.key and not folder.generic and project.project_id:
            roots.setdefault(folder.key, set()).add(project.project_id)
    labels = {}
    for cid, chat in history.chats.items():
        if chat.engine != 'codex':
            continue
        explicit = apps.assignments.get(cid.removeprefix('codex:'))
        if explicit in known:
            labels[cid] = str(explicit)
        elif len(projects := roots.get(folders.describe(chat.recorded_folder).key, set())) == 1:
            labels[cid] = next(iter(projects))
    return labels


def split(labels: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    # Split by project rather than by pair, so no related chat appears in both
    # partitions. Deterministic and independent of grouping results or sizes.
    projects = sorted(set(labels.values()), key=lambda pid: hashlib.sha256(pid.encode()).digest())
    holdout = set(projects[::2])
    return ({cid: pid for cid, pid in labels.items() if pid not in holdout},
            {cid: pid for cid, pid in labels.items() if pid in holdout})


def score(labels: dict[str, str], result: Composition) -> tuple[dict, dict]:
    buckets = {cid: index for index, group in enumerate(result.groups) for cid in group.chats}
    outcomes = Counter()
    errors = {'wrong_merges': Counter(), 'missed_merges': Counter()}
    examples: dict[str, list[tuple[str, str]]] = {'wrong_merges': [], 'missed_merges': []}
    for a, b in combinations(sorted(labels), 2):
        same = labels[a] == labels[b]
        predicted = a in buckets and buckets[a] == buckets.get(b)
        if predicted and not same:
            kind = 'wrong_merges'
        elif same and not predicted:
            kind = 'missed_merges'
        else:
            outcomes['tp' if same else 'tn'] += 1
            continue
        outcomes['fp' if predicted else 'fn'] += 1
        errors[kind][tuple(sorted((labels[a], labels[b])))] += 1
        if len(examples[kind]) < 6:
            examples[kind].append((a, b))
    tp, fp, fn, tn = (outcomes[key] for key in ('tp', 'fp', 'fn', 'tn'))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return dict(chats=len(labels), projects=len(set(labels.values())), pairs=tp + fp + fn + tn,
                tp=tp, fp=fp, fn=fn, tn=tn, precision=precision, recall=recall), {
                    key: {'buckets': [{'projects': pair, 'pairs': count} for pair, count in counter.most_common()],
                          'examples': examples[key]} for key, counter in errors.items()}


def case_ids(history: Inventory, labels: dict[str, str], apps: AppProjects,
             source_name: str, project_name: str) -> tuple[set[str], set[str]]:
    targets = {p.project_id for p in apps.local if p.name.casefold() == project_name.casefold()}
    sources = {cid for cid, chat in history.chats.items() if chat.engine == 'codex'
               and Path(chat.card.started).name.casefold() == source_name.casefold()}
    return sources, {cid for cid, pid in labels.items() if pid in targets} - sources


def case_score(result: Composition, sources: set[str], targets: set[str]) -> dict:
    links = {cid: len(targets.intersection(group.chats)) for group in result.groups
             for cid in sources.intersection(group.chats)}
    return dict(source_chats=len(sources), target_chats=len(targets),
                linked_sources=sum(count > 0 for count in links.values()),
                linked_pairs=sum(links.values()))


def _private_examples(details: dict, history: Inventory, apps: AppProjects) -> dict:
    names = {project.project_id: excerpt(project.name, 120) for project in apps.local}
    for errors in details.values():
        for bucket in errors['buckets']:
            bucket['projects'] = [names.get(pid, pid) for pid in bucket['projects']]
        errors['examples'] = [[{'id': cid, 'title': history.chats[cid].card.title,
                                'folder': excerpt(history.chats[cid].card.started, 400)} for cid in pair]
                              for pair in errors['examples']]
    return details


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engines', choices=('none', 'claude', 'codex', 'both'), default='none',
                        help='Explicit permission to send redacted excerpts to the selected provider(s).')
    parser.add_argument('--claude-calls', type=int, choices=range(13), default=12)
    parser.add_argument('--codex-calls', type=int, choices=range(26), default=25)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--unlock-vault', action='store_true', help='Unlock this process with a hidden local prompt.')
    parser.add_argument('--journal', type=Path, help='Append real-history error detail to a private journal.')
    parser.add_argument('--case-from', default='')
    parser.add_argument('--case-project', default='')
    parser.add_argument('--seconds', type=int, default=0, help='Cooperative wall-clock limit between work items.')
    args = parser.parse_args()
    if args.unlock_vault and secrets_store.is_locked():
        if not sys.stdin.isatty():
            parser.error('--unlock-vault requires an interactive terminal')
        try:
            secrets_store.unlock_with_passphrase(getpass.getpass('Vault passphrase: '))
        except secrets_store.SecretsError as exc:
            parser.exit(2, f'Vault unlock failed: {exc}\n')
    start = time.monotonic()

    def cancelled() -> bool:
        return bool(args.seconds and time.monotonic() - start >= args.seconds)

    def progress(update: ScanProgress) -> None:
        if update.completed % 1000 == 0:
            print(f'{update.phase} {update.completed} / {update.total or "?"}', file=sys.stderr, flush=True)

    try:
        with open_cache(args.cache) as cache:
            history = inventory(cache=cache, cancelled=cancelled, progress=progress)
            scan_seconds = time.monotonic() - start
            apps = read_app_projects(agent_runtime._CODEX_HOME.parent)
            labels = truth(history, apps)
            calibration, holdout = split(labels)
            sources, targets = case_ids(history, labels, apps, args.case_from, args.case_project)
            full = group_by_facts(history, apps)
            full_seconds = time.monotonic() - start
            blind = group_by_facts(history, blind=True)
            input_ids = holdout.keys() | sources | targets
            evaluation = Inventory(chats={cid: history.chats[cid] for cid in input_ids})
            summary = {
                'inventory': dict(discovered=history.total, eligible=len(history.chats), grouped=full.grouped,
                                  groups=len(full.groups), not_sorted=len(full.not_sorted), excluded=dict(history.excluded),
                                  duplicates=history.duplicates, discovery_errors=dict(history.errors),
                                  files_read=history.files_read, cache_hits=history.cache_hits,
                                  scan_seconds=round(scan_seconds, 2), full_baseline_seconds=round(full_seconds, 2),
                                  engines=Counter(chat.engine for chat in history.chats.values()),
                                  not_sorted_reasons=Counter(full.not_sorted.values())),
                'calibration': score(calibration, blind)[0], 'holdout': {},
            }
            private = {}
            for provider in ('none', 'claude', 'codex'):
                if provider != 'none' and args.engines not in (provider, 'both'):
                    continue
                begin = time.monotonic()
                composition = blind if provider == 'none' else refine(
                    evaluation, group_by_facts(evaluation, blind=True), provider=provider,
                    max_calls=args.claude_calls if provider == 'claude' else args.codex_calls,
                    blind=True, cache=cache, cancelled=cancelled, progress=progress)
                stats, errors = score(holdout, composition)
                fallback = composition.fallback
                model_ran = (bool(composition.model_calls or composition.model_cache_hits)
                             and fallback in ('', 'model_call_budget_reached'))
                summary['holdout'][provider] = {
                    'score': stats if provider == 'none' or model_ran else None,
                    'fallback_score': stats if fallback and not model_ran else None,
                    'case': case_score(composition, sources, targets) if provider == 'none' or model_ran else None,
                    'fallback': fallback or None, 'model_calls': composition.model_calls,
                    'model_attempts': composition.model_attempts, 'cached_calls': composition.model_cache_hits,
                    'seconds': round(time.monotonic() - begin, 2),
                }
                private[provider] = _private_examples(errors, history, apps)
            summary['elapsed_seconds'] = round(time.monotonic() - start, 2)
    except ScanCancelled:
        parser.exit(2, f'Project composition was cancelled after {time.monotonic() - start:.2f}s.\n')
    # JSON on stdout has counts only. Real names and excerpts stay in the journal.
    if args.journal:
        with args.journal.open('a', encoding='utf-8') as journal:
            journal.write('\n### Local accuracy run\n\n```json\n')
            json.dump({'summary': summary, 'errors': private}, journal, indent=2, ensure_ascii=False)
            journal.write('\n```\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
