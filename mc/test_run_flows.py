"""One progress record per test flow: launcher parents and their per-unit runs.

The launcher makes one parent run per invocation and one child per command, and
caps a manifest at 128 units, so one suite can be several parents. Parents with
the same ``job_id`` and owner are one flow; a parent with no ``job_id`` is its
own flow. This is the only place a flow's numbers are computed: the chat card,
the project panel and the Floor all draw what this returns.

``build`` is pure (canonical snapshots in, flows out). ``read`` is the storage
adapter. Nothing here writes a run.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Collection, Iterable, Mapping
from typing import Any

from mc import agent_jobs
from mc.test_run_runtime_index import PARENT_RUNNER
from mc.test_run_store import TERMINAL_STATES, TestRunStore

FAILED_STATES = frozenset({'failed', 'error', 'timeout', 'cancelled'})
MAX_FLOWS = 50               # plus every active one
MAX_TEST_NAMES = 5           # failing test ids listed under one failed unit
MIN_UNITS_FOR_ETA = 3        # fewer finished units than this: no time estimate

_guard = threading.Lock()
# (store root, project) -> run_id -> (file version, snapshot)
_seen: dict[tuple[str, str], dict[str, tuple[Any, dict[str, Any]]]] = {}
# (store root, run_id) -> script name; a run's name never changes once recorded
_names: dict[tuple[str, str], str] = {}


def _unit_name(run: Mapping[str, Any]) -> str:
    """The script's file name when recorded, else the launcher's command label."""
    label = str(run.get('unit_name') or run.get('display_label') or 'unit')
    return label.removeprefix('Smoke script ')


def _part(parent: Mapping[str, Any], kids: list[Mapping[str, Any]]) -> dict[str, Any]:
    ended = parent['state'] in TERMINAL_STATES
    counts = parent.get('counts') or {}
    failed_kids = [k for k in kids if k['state'] in FAILED_STATES]
    passed_kids = [k for k in kids if k['state'] == 'passed']
    # A child left open under a finished parent is not running anything.
    running_kids = [] if ended else [k for k in kids if k['state'] not in TERMINAL_STATES]
    # A child's own exit lands before the parent's unit report: take the later.
    failed = max(counts.get('fail', 0) + counts.get('error', 0), len(failed_kids))
    passed = max(counts.get('pass', 0), len(passed_kids))
    total = parent.get('selected_total')
    done = max(parent.get('completed') or 0, passed + failed)
    if total is not None:
        done = min(done, total)

    failed_units = []
    for kid in failed_kids:
        names = [str(f.get('name'))[:300] for f in kid.get('latest_failures') or []]
        name = _unit_name(kid)
        # A script's only "test" is itself; do not list its name twice.
        names = [n for n in names if n != name]
        failed_units.append({'name': name, 'state': kid['state'], 'tests': names[:MAX_TEST_NAMES],
                             'test_total': len(names) and kid.get('failure_total', len(names))})
    # The parent saw a failure whose child never enrolled: keep it listed.
    missing = failed - len(failed_units)
    if missing > 0:
        known = {str(k.get('display_label', '')).rsplit(' ', 1)[-1] for k in failed_kids}
        for item in parent.get('latest_failures') or []:
            number = str(item.get('name', '')).removeprefix('unit-')
            if missing and number not in known:
                failed_units.append({'name': f'Command {number}', 'state': 'failed',
                                     'tests': [], 'test_total': 0})
                missing -= 1
    return {
        'run_id': parent['run_id'], 'state': parent['state'], 'total': total, 'done': done,
        'passed': passed, 'failed': failed,
        'running': [{'name': _unit_name(k), 'unit': k.get('unit'), 'completed': k.get('completed'),
                     'total': k.get('selected_total'),
                     'failed': k.get('failure_total') or 0} for k in running_kids],
        'failed_units': failed_units,
        'passed_units': [_unit_name(k) for k in passed_kids],
    }


def _verdict(parts: list[dict[str, Any]], active_part: bool, failed: int) -> str:
    states = {p['state'] for p in parts}
    if active_part:
        return 'running'
    if failed or states & {'failed', 'error'}:
        return 'failed'
    for state in ('timeout', 'lost', 'cancelled', 'no_tests'):
        if state in states:
            return state
    return 'passed'


def _flow(parents: list[Mapping[str, Any]], children: Mapping[str, list[Mapping[str, Any]]],
          now: float, live_jobs: Collection[str]) -> dict[str, Any]:
    parents = sorted(parents, key=lambda r: (r['created_at'], r['run_id']))
    parts, run_ids, kids_updated = [], [], []
    for parent in parents:
        kids = sorted((k for k in children.get(parent['run_id'], [])
                       if k['owner_session_id'] == parent['owner_session_id']),
                      key=lambda r: (r['created_at'], r['run_id']))
        parts.append(_part(parent, kids))
        run_ids += [parent['run_id'], *(k['run_id'] for k in kids)]
        kids_updated += [k['updated_at'] for k in kids]

    open_index = next((i for i, p in enumerate(parts) if p['state'] not in TERMINAL_STATES), None)
    active_part = open_index is not None
    job_id = parents[0].get('job_id')
    # The next manifest is unknown until it enrolls: a live job is not a verdict.
    job_running = bool(job_id) and job_id in live_jobs
    total = (None if any(p['total'] is None for p in parts) else sum(p['total'] for p in parts))
    done = sum(p['done'] for p in parts)
    failed = sum(p['failed'] for p in parts)
    running = [u for p in parts for u in p['running']]
    complete = all(r.get('capture') == 'complete' for r in parents)
    percent = 100 * done // total if total and complete and done <= total else None

    started = parents[0]['created_at']
    ends = [r['finished_at'] if r.get('finished_at') is not None else r['updated_at'] for r in parents]
    end = now if (active_part or job_running) else max(ends)
    elapsed = max(0.0, end - started)
    eta = None
    if (active_part and percent is not None and total is not None
            and MIN_UNITS_FOR_ETA <= done < total):
        eta = round(elapsed / done * (total - done))
    remaining = max(0, total - done) if total is not None else None

    return {
        'flow_id': parents[0]['run_id'], 'run_ids': run_ids, 'job_id': job_id,
        'owner_session_id': parents[0]['owner_session_id'],
        'label': parents[0].get('display_label') or 'Test run',
        'state': _verdict(parts, active_part, failed),
        'active': active_part or job_running,
        'job_running': job_running and not active_part,
        'parts': [{k: p[k] for k in ('run_id', 'state', 'total', 'done', 'passed', 'failed')}
                  for p in parts],
        'part_index': None if open_index is None else open_index + 1,
        'total': total, 'done': done, 'percent': percent,
        'passed': sum(p['passed'] for p in parts), 'failed': failed,
        'waiting': max(0, remaining - len(running)) if active_part and remaining is not None else 0,
        'not_run': remaining if not active_part and remaining is not None else 0,
        'running': running,
        'failed_units': [u for p in parts for u in p['failed_units']],
        'passed_units': [n for p in parts for n in p['passed_units']],
        'capture_complete': complete,
        'started_at': started, 'elapsed_seconds': round(elapsed), 'eta_seconds': eta,
        'updated_at': max([r['updated_at'] for r in parents] + kids_updated),
    }


def build(runs: Iterable[Mapping[str, Any]], *, now: float,
          live_jobs: Collection[str] = frozenset()) -> list[dict[str, Any]]:
    """Flows for the launcher parents in ``runs``, newest first.

    Runs that are neither a launcher parent nor a child of one are not flows
    and are left to the callers' single-run display.
    """
    children: dict[str, list[Mapping[str, Any]]] = {}
    groups: dict[tuple[str | None, ...], list[Mapping[str, Any]]] = {}
    for run in runs:
        parent_id = run.get('parent_run_id')
        if parent_id is not None:
            children.setdefault(parent_id, []).append(run)
        elif run.get('runner') == PARENT_RUNNER:
            job_id = run.get('job_id')
            key = (('job', job_id, run['owner_session_id']) if job_id
                   else ('run', run['run_id']))
            groups.setdefault(key, []).append(run)
    flows = [_flow(parents, children, now, live_jobs) for parents in groups.values()]
    flows.sort(key=lambda f: (f['started_at'], f['flow_id']), reverse=True)
    return flows


def compact(flow: Mapping[str, Any]) -> dict[str, Any]:
    """The flow without its per-unit lists, for the Floor poll."""
    return {k: v for k, v in flow.items() if k not in ('run_ids', 'passed_units', 'failed_units')}


def _recorded_name(store: TestRunStore, project_id: str, run: Mapping[str, Any]) -> str | None:
    """A Node unit records its script name only in its events, not its snapshot."""
    key = (str(store.root), run['run_id'])
    name = _names.get(key)
    if name is None:
        for event in store.events(project_id, run['run_id']):
            if event['type'] in ('unit_started', 'unit_report'):
                name = _names[key] = event['payload']['unit_id']
                break
    return name


def _with_unit_name(store: TestRunStore, project_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    if snapshot.get('parent_run_id') and snapshot.get('runner') == 'node-script':
        return {**snapshot, 'unit_name': _recorded_name(store, project_id, snapshot)}
    return snapshot


def _snapshots(store: TestRunStore, project_id: str) -> list[dict[str, Any]]:
    """Every run of the project. An unchanged file costs one stat."""
    key = (str(store.root), project_id)
    with _guard:
        before = _seen.get(key, {})
    after: dict[str, tuple[Any, dict[str, Any]]] = {}
    for run_id, version in store.versions(project_id):
        held = before.get(run_id)
        if held is not None and held[0] == version:
            after[run_id] = held
            continue
        try:
            snapshot = _with_unit_name(store, project_id, store.get(project_id, run_id))
        except KeyError:
            continue  # expired between the listing and the read
        after[run_id] = (version, snapshot)
    with _guard:
        _seen[key] = after
        for run_id in before.keys() - after.keys():
            _names.pop((key[0], run_id), None)
    return [snapshot for _, snapshot in after.values()]


def _build_live(runs: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    jobs = {r['job_id'] for r in runs if r.get('job_id') and r.get('runner') == PARENT_RUNNER}
    return build(runs, now=now, live_jobs={j for j in jobs if agent_jobs.is_running(j)})


def read_floor(store: TestRunStore, project_id: str,
               active: Collection[dict[str, Any]]) -> list[dict[str, Any]]:
    """Roll up only the flows of the launcher roots already read by Floor."""
    runs = [_with_unit_name(store, project_id, snapshot)
            for snapshot in store.runtime_flow_snapshots(project_id, active)]
    return _build_live(runs, time.time())


def read(store: TestRunStore, project_id: str, *, owner_session_id: str | None = None,
         now: float | None = None) -> list[dict[str, Any]]:
    """Flows for one project: every active one and the newest finished ones."""
    return recent_flows(project_snapshots(store, project_id, owner_session_id), now=now)


def project_snapshots(store: TestRunStore, project_id: str,
                      owner_session_id: str | None) -> list[dict[str, Any]]:
    return [r for r in _snapshots(store, project_id)
            if owner_session_id is None or r['owner_session_id'] == owner_session_id]


def recent_flows(runs: list[dict[str, Any]], *, now: float | None = None) -> list[dict[str, Any]]:
    flows = _build_live(runs, time.time() if now is None else now)
    return [f for i, f in enumerate(flows) if i < MAX_FLOWS or f['active']]
