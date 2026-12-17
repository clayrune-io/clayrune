"""Incremental dashboard test-run reads, scoped to a project and page."""

from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock
from typing import Any

from mc import test_run_flows
from mc.test_run_store import TestRunStore


_REVISIONS = 64
_lock = Lock()
_seen: OrderedDict[tuple[str, str, str | None, int, int, str],
                   tuple[dict[str, tuple[int, str]], dict[str, str]]] = OrderedDict()


def poll_page(store: TestRunStore, project_id: str, *, owner_session_id: str | None,
              limit: int, offset: int, since: str) -> dict[str, Any]:
    snapshots = test_run_flows.project_snapshots(store, project_id, owner_session_id)
    snapshots.sort(key=lambda r: (r['created_at'], r['run_id']), reverse=True)
    rows = [{key: value for key, value in run.items() if key != 'unit_name'}
            for run in snapshots[offset:offset + limit]]
    flows = [] if offset else test_run_flows.recent_flows(snapshots)
    run_versions = {r['run_id']: (r['seq'], r['state']) for r in rows}
    flow_versions = {f['flow_id']: sha256(json.dumps(f, sort_keys=True).encode()).hexdigest()
                     for f in flows}
    revision = sha256(json.dumps((run_versions, flow_versions), sort_keys=True).encode()).hexdigest()
    scope = (str(store.root), project_id, owner_session_id, limit, offset)
    with _lock:
        previous = _seen.get((*scope, since))
        key = (*scope, revision)
        _seen[key] = (run_versions, flow_versions)
        _seen.move_to_end(key)
        if len(_seen) > _REVISIONS:
            _seen.popitem(last=False)

    body: dict[str, Any] = {'revision': revision, 'page_size': len(rows)}
    if previous is None:
        return {**body, 'runs': rows, 'flows': flows}
    old_runs, old_flows = previous
    return {
        **body, 'delta': True,
        'runs': [r for r in rows if old_runs.get(r['run_id']) != run_versions[r['run_id']]],
        'flows': [f for f in flows if old_flows.get(f['flow_id']) != flow_versions[f['flow_id']]],
        'removed_flows': sorted(old_flows.keys() - flow_versions.keys()),
    }
