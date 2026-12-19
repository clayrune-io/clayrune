#!/usr/bin/env python3
"""Report on the per-session outcome records (docs/LEARNING_OUTCOMES.md).

    python tools/learning-outcomes.py                    # what is on record
    python tools/learning-outcomes.py --build 14 --out _scratch/outcomes

`--build` reads the last N days of real sessions and writes their records to
`--out`; it changes nothing under the data root.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mc import learning_outcomes as outcomes  # noqa: E402
from mc import learning_outcomes_store as store  # noqa: E402
from mc import learning_score  # noqa: E402

NULLABLE = ('model', 'agent_type', 'trigger', 'spawner_session', 'started_at', 'ended_at',
            'attended', 'human_messages', 'sent_back', 'verdict', 'reason', 'tool_errors',
            'retries', 'error_signatures', 'tests_passed_at_end', 'tokens_in', 'tokens_out',
            'commits', 'landed')


def load_config(data_root: Path) -> dict:
    try:
        return json.loads((data_root / 'config.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def load_project(data_root: Path, project_id: str) -> dict:
    try:
        record = json.loads((data_root / 'data' / 'projects' / f'{project_id}.json')
                            .read_text(encoding='utf-8'))
    except (OSError, ValueError):
        record = {}
    return dict(record, id=project_id)


def agent_logs(data_root: Path):
    """(project_id, rows or None when the log cannot be read)."""
    for path in sorted((data_root / 'data' / 'projects').glob('*_agent_log.json')):
        pid = path.name[:-len('_agent_log.json')]
        try:
            rows = json.loads(path.read_text(encoding='utf-8'))
            assert isinstance(rows, list)
        except (OSError, ValueError, AssertionError):
            rows = None
        if pid != '_incognito':
            yield pid, rows


def eligible(rows: list, since: datetime):
    """Sessions of an agent log active since `since` -> (rows, left-out counts)."""
    recent = [r for r in rows if isinstance(r, dict)
              and (outcomes.parse_time(r.get('ts')) or since) >= since]
    return outcomes.sessions(recent)


def build(data_root: Path, days: int, out: Path) -> dict:
    """Write records for the window into `out`. -> coverage per project."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    coverage = {}
    for pid, rows in agent_logs(data_root):
        if rows is None:
            coverage[pid] = {'unreadable_log': True}
            continue
        keep, left = eligible(rows, since)
        ctx = outcomes.Context(data_root / 'data', load_project(data_root, pid))
        store.ROOT = data_root / 'data' / 'learning'      # the live send counts
        records, failed, sandboxed = [], [], 0
        for row in keep:
            try:
                record = outcomes.build(ctx, row)
            except Exception as e:
                failed.append(f"{row.get('session_id')}: {type(e).__name__}: {e}")
                continue
            if record is None:
                sandboxed += 1
            else:
                records.append(record)
        store.ROOT = out
        for record in records:
            store.append(pid, record)
        coverage[pid] = dict(left, sessions=len(keep), records=len(records),
                             sandboxed=sandboxed, failed=failed)
    return coverage


def coverage_from_store(data_root: Path, days: int) -> dict:
    """Records on file against sessions in the agent log, from the switch-on."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    switched_on = outcomes.parse_time(store.since())
    if switched_on:
        since = max(since, switched_on)
    coverage = {}
    for pid, rows in agent_logs(data_root):
        if rows is None:
            coverage[pid] = {'unreadable_log': True}
            continue
        keep, left = eligible(rows, since)
        have = store.latest(pid)
        coverage[pid] = dict(left, sessions=len(keep),
                             records=sum(1 for r in keep if r['session_id'] in have))
    return coverage


def report(coverage: dict, config: dict) -> str:
    groups: dict = collections.defaultdict(list)
    for pid in store.projects():
        for record, followup in store.latest(pid).values():
            groups[(pid, record.get('engine') or '?')].append((record, followup))
    lines = ['Score: 1.0 minus per-event weights, floor 0. Every message a person typed counts',
             'as a correction, which overstates. Unknown fields take nothing off.',
             f'Weights: {learning_score.weights(config)}', '',
             '| project | engine | sessions | mean | sd | sent back / reviewed |',
             '|---|---|---|---|---|---|']
    everything: list = []
    for (pid, engine), pairs in sorted(groups.items()):
        scores = [learning_score.score(r, f, config) for r, f in pairs]
        everything += pairs
        lines.append(_row(pid, engine, scores, pairs))
    by_engine: dict = collections.defaultdict(list)
    for record, followup in everything:
        by_engine[record.get('engine') or '?'].append((record, followup))
    for engine, pairs in sorted(by_engine.items()):
        scores = [learning_score.score(r, f, config) for r, f in pairs]
        lines.append(_row('ALL', engine, scores, pairs))

    lines += ['', 'Top 10 error signatures (by sessions, then occurrences):']
    seen: dict = collections.defaultdict(lambda: [0, 0])
    for record, _ in everything:
        for sig, n in (record.get('error_signatures') or {}).items():
            seen[sig][0] += 1
            seen[sig][1] += n
    for sig, (sessions, n) in sorted(seen.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))[:10]:
        lines.append(f'  {sig}  sessions={sessions}  occurrences={n}')

    lines += ['', 'Unknown (null) fields per engine, records with it unknown / records:']
    for engine, pairs in sorted(by_engine.items()):
        total = len(pairs)
        nulls = {f: sum(1 for r, _ in pairs if r.get(f) is None) for f in NULLABLE}
        lines.append(f'  {engine} ({total}): '
                     + (', '.join(f'{f} {n}' for f, n in nulls.items() if n) or 'none'))
        transcripts = collections.Counter(r.get('transcript') for r, _ in pairs)
        lines.append(f'    transcripts: {dict(transcripts)}')

    lines += ['', 'Coverage (records / sessions in the agent log):']
    have = total = 0
    for pid, c in sorted(coverage.items()):
        if c.get('unreadable_log'):
            lines.append(f'  {pid}: AGENT LOG UNREADABLE')
            continue
        if not any((c.get('sessions'), c.get('off_record'), c.get('backfill'))):
            continue
        have += c['records']
        total += c['sessions']
        extra = ''.join(f', {k} {c[k]}' for k in ('off_record', 'backfill', 'sandboxed') if c.get(k))
        lines.append(f"  {pid}: {c['records']}/{c['sessions']}{extra}")
        lines += [f'    FAILED {f}' for f in c.get('failed') or ()]
    lines.append(f'  ALL: {have}/{total}')
    lines.append('Not in the counts: off_record (incognito or forgotten), backfill (rows rebuilt '
                 'from a transcript, no Clayrune session).')
    lines.append('The agent log keeps 500 rows per project; anything older is not counted.')
    return '\n'.join(lines)


def _row(pid, engine, scores, pairs) -> str:
    reviewed = [r for r, _ in pairs if r.get('sent_back') is not None]
    back = sum(1 for r in reviewed if r['sent_back'])
    sd = f'{statistics.stdev(scores):.3f}' if len(scores) > 1 else 'n/a'
    share = f'{back}/{len(reviewed)} ({back / len(reviewed):.0%})' if reviewed else 'no reviews'
    return (f'| {pid} | {engine} | {len(scores)} | {statistics.mean(scores):.3f} | {sd} '
            f'| {share} |')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data-root', type=Path, default=ROOT,
                    help='the installation that holds data/ (default: this checkout)')
    ap.add_argument('--days', type=int, default=14, help='coverage window')
    ap.add_argument('--build', type=int, metavar='DAYS',
                    help='build records for the last DAYS into --out first')
    ap.add_argument('--out', type=Path, help='where --build writes')
    args = ap.parse_args(argv)
    data_root = args.data_root.resolve()
    if args.build:
        if not args.out:
            ap.error('--build needs --out')
        out = args.out.resolve()
        if (data_root / 'data') in out.parents:
            ap.error('--out must be outside the data directory')
        if (out / 'outcomes').exists():
            ap.error(f'{out} already holds records; pick an empty directory')
        coverage = build(data_root, args.build, out)
        store.ROOT = out
    else:
        store.ROOT = data_root / 'data' / 'learning'
        coverage = coverage_from_store(data_root, args.days)
    print(report(coverage, load_config(data_root)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
