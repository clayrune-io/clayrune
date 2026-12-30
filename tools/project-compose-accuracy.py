#!/usr/bin/env python3
"""Score project composition on masked chat memberships and audit reachable pairs."""
from __future__ import annotations

import argparse
import getpass
import json
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from copy import deepcopy
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mc import agent_runtime, locations, secrets_store  # noqa: E402
from mc.codex_app_projects import AppProjects, read_app_projects  # noqa: E402
from mc.project_compose_cache import ComposeCache, open_cache  # noqa: E402
from mc.project_compose_grouping import Composition, group_by_facts  # noqa: E402
from mc.project_compose_inventory import Inventory, ScanCancelled, ScanProgress, inventory  # noqa: E402
from mc.project_compose_model import refine  # noqa: E402
from mc.project_compose_redaction import excerpt  # noqa: E402
from tools.project_compose_benchmark import (  # noqa: E402
    cohort_counts, mask, plan_counts, reachable, registered_projects, sample, split, truth)


def score(labels: dict[str, str], result: Composition, masked: set[str] | None = None) -> tuple[dict, dict]:
    buckets = {cid: index for index, group in enumerate(result.groups) for cid in group.chats}
    outcomes = Counter()
    errors = {'wrong_merges': Counter(), 'missed_merges': Counter()}
    examples: dict[str, list[tuple[str, str]]] = {'wrong_merges': [], 'missed_merges': []}
    for a, b in combinations(sorted(labels), 2):
        if masked is not None and a not in masked and b not in masked:
            continue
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
    if not source_name or not project_name:
        return set(), set()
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


@contextmanager
def _benchmark_cache(path: Path | None, read_only: bool):
    if not read_only:
        with open_cache(path) as cache:
            yield cache
        return
    if path is None:
        path = locations.clayrune_home() / 'cache' / 'project-compose.sqlite'
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(':memory:')) as snapshot:
            source.backup(snapshot)
            yield ComposeCache(snapshot)


def _budget_ceiling(history: Inventory, base: Composition, truth_labels: dict[str, str],
                    partitions: dict[str, dict[str, str]], masked: set[str], budget: int) -> dict:
    ideal, calls = reachable(history, base, truth_labels, budget)
    partitions_stats = {}
    for name, labels in partitions.items():
        stats, _ = score(labels, ideal, masked)
        partitions_stats[name] = dict(reachable=stats['tp'], true_pairs=stats['tp'] + stats['fn'],
                                      recall=stats['recall'])
    return dict(budget=budget, calls=calls, **partitions_stats)


def _ceiling_allows_calls(ceiling: dict) -> bool:
    return all(stats['true_pairs'] and 10 * stats['reachable'] >= 9 * stats['true_pairs']
               for stats in (ceiling['calibration'], ceiling['holdout']))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engines', choices=('none', 'claude', 'codex', 'both'), default='none',
                        help='Explicit permission to send redacted excerpts to the selected provider(s).')
    parser.add_argument('--claude-calls', type=int, choices=range(13), default=12)
    parser.add_argument('--codex-calls', type=int, choices=range(26), default=25)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--read-only-cache', action='store_true', help='Use a private in-memory snapshot of the cache.')
    parser.add_argument('--projects-dir', type=Path, default=locations.data_root() / 'data' / 'projects',
                        help='Read registered Clayrune project roots as additional ground truth.')
    parser.add_argument('--calibration-project', action='append', default=[], metavar='ID',
                        help='Keep an already inspected project out of holdout. Repeat for each project.')
    parser.add_argument('--unlock-vault', action='store_true', help='Unlock this process with a hidden local prompt.')
    parser.add_argument('--journal', type=Path, help='Append real-history error detail to a private journal.')
    parser.add_argument('--case-from', default='')
    parser.add_argument('--case-project', default='')
    parser.add_argument('--seconds', type=int, default=0, help='Cooperative wall-clock limit between work items.')
    args = parser.parse_args()
    start = time.monotonic()

    def cancelled() -> bool:
        return bool(args.seconds and time.monotonic() - start >= args.seconds)

    def progress(update: ScanProgress) -> None:
        if update.completed % 1000 == 0:
            print(f'{update.phase} {update.completed} / {update.total or "?"}', file=sys.stderr, flush=True)

    try:
        with _benchmark_cache(args.cache, args.read_only_cache) as cache:
            history = inventory(cache=cache, cancelled=cancelled, progress=progress)
            scan_seconds = time.monotonic() - start
            apps = read_app_projects(agent_runtime._CODEX_HOME.parent, include_assignments=True)
            registered = registered_projects(args.projects_dir, apps)
            labels = truth(history, registered)
            cohort, masked = sample(history, labels)
            calibration, holdout = split(cohort, calibration_projects=frozenset(args.calibration_project))
            partitions = {'calibration': calibration, 'holdout': holdout}
            sources, targets = case_ids(history, labels, apps, args.case_from, args.case_project)
            full = group_by_facts(history, apps)
            full_seconds = time.monotonic() - start
            masked_history, masked_apps = mask(history, apps, masked | sources)
            blind = group_by_facts(masked_history, masked_apps)
            budgets = {'claude': args.claude_calls, 'codex': args.codex_calls}
            by_budget = {budget: _budget_ceiling(masked_history, blind, labels, partitions, masked, budget)
                         for budget in set(budgets.values())}
            ceilings = {engine: by_budget[budget] for engine, budget in budgets.items()}
            summary = {
                'inventory': dict(discovered=history.total, eligible=len(history.chats), grouped=full.grouped,
                                  groups=len(full.groups), not_sorted=len(full.not_sorted), excluded=dict(history.excluded),
                                  duplicates=history.duplicates, discovery_errors=dict(history.errors),
                                  files_read=history.files_read, cache_hits=history.cache_hits,
                                  scan_seconds=round(scan_seconds, 2), full_baseline_seconds=round(full_seconds, 2),
                                  engines=Counter(chat.engine for chat in history.chats.values()),
                                  not_sorted_reasons=Counter(full.not_sorted.values())),
                'whole_history_plan': plan_counts(history, full),
                'masked_history_plan': plan_counts(masked_history, blind),
                'cohorts': {name: cohort_counts(history, part, masked.intersection(part))
                            for name, part in partitions.items()},
                'ceiling': ceilings,
                'calibration': score(calibration, blind, masked)[0], 'holdout': {},
            }
            private = {}
            if (args.unlock_vault and any(args.engines in (engine, 'both') and _ceiling_allows_calls(ceiling)
                                          for engine, ceiling in ceilings.items()) and secrets_store.is_locked()):
                if not sys.stdin.isatty():
                    parser.error('--unlock-vault requires an interactive terminal')
                try:
                    secrets_store.unlock_with_passphrase(getpass.getpass('Vault passphrase: '))
                except secrets_store.SecretsError as exc:
                    parser.exit(2, f'Vault unlock failed: {exc}\n')
            for provider in ('none', 'claude', 'codex'):
                if provider != 'none' and args.engines not in (provider, 'both'):
                    continue
                begin = time.monotonic()
                composition = deepcopy(blind)
                if provider != 'none':
                    if _ceiling_allows_calls(ceilings[provider]):
                        composition = refine(masked_history, composition, provider=provider,
                                             max_calls=budgets[provider], cache=cache,
                                             cancelled=cancelled, progress=progress)
                    else:
                        composition.fallback = 'reachable_ceiling_below_90_percent_or_no_true_pairs'
                stats, errors = score(holdout, composition, masked)
                fallback = composition.fallback
                model_ran = composition.partial or (not fallback and bool(
                    composition.model_calls or composition.model_cache_hits))
                summary['holdout'][provider] = {
                    'score': stats if provider == 'none' or model_ran else None,
                    'fallback_score': stats if fallback and not model_ran else None,
                    'case': case_score(composition, sources, targets) if provider == 'none' or model_ran else None,
                    'fallback': fallback or None, 'partial': composition.partial,
                    'model_calls': composition.model_calls,
                    'model_attempts': composition.model_attempts, 'cached_calls': composition.model_cache_hits,
                    'seconds': round(time.monotonic() - begin, 2),
                }
                private[provider] = _private_examples(errors, history, registered)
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
