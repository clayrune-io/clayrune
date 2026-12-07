"""A 163-script suite in two parts, rolled up by the real server code, as JSON."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mc import test_run_flows, test_run_floor  # noqa: E402

PID, SID, JOB = sys.argv[1], sys.argv[2], 'fixture-job'
T0 = 1_000_000.0


def run(run_id, *, runner, state, total, completed, created, parent=None, fail=0, label=''):
    counts = dict(pass_=0, fail=fail, skip=0, error=0, xfail=0, xpass=0)
    counts['pass'] = completed - fail
    del counts['pass_']
    return dict(run_id=run_id, project_id=PID, owner_session_id=SID, state=state, seq=1,
                parent_run_id=parent, runner=runner, unit='script', source='wrapper', job_id=JOB,
                selected_total=total, completed=completed, counts=counts, capture='complete',
                latest_failures=[], failure_total=fail, total_revision=1, total_recalculated=False,
                collection_errors=0, not_run=None, eta_seconds=None, exit_code=None,
                display_label=label, created_at=created, updated_at=created + 5,
                finished_at=None if state == 'running' else created + 5)


def hex_id(n):
    return f'{n:032x}'


def suite(parents):
    runs, number = [], 0
    for part, (pid_, total, done, state, fail) in enumerate(parents):
        started = T0 + part * 500
        runs.append(run(pid_, runner='launcher', state=state, total=total, completed=done,
                        fail=fail, created=started, label='Reported test commands'))
        # Part 1: all finished. Part 2: 20 finished, one running, the rest not enrolled.
        for i in range(done + (state == 'running')):
            number += 1
            bad = number == 7
            child_state = 'failed' if bad else 'running' if i == done else 'passed'
            child = run(hex_id(100 + number), runner='node-script', state=child_state, total=1,
                        completed=0 if child_state == 'running' else 1, fail=int(bad), parent=pid_,
                        created=started + i + 1, label=f'Node command {i + 1}')
            child['unit_name'] = 'desk-v1-failing-case.mjs' if bad else f'desk-smoke-{number:03d}.mjs'
            runs.append(child)
    return runs


runs = suite([(hex_id(1), 82, 82, 'failed', 1), (hex_id(2), 81, 20, 'running', 0)])
done = suite([(hex_id(1), 82, 82, 'failed', 1), (hex_id(2), 81, 81, 'passed', 0)])
now = T0 + 700
flows = test_run_flows.build(runs, now=now, live_jobs={JOB})
sessions = {SID: {'session_id': SID, 'project_id': PID}}
active = [r for r in runs if r['state'] == 'running']
floor = test_run_floor.project(PID, active, sessions, flows)
newest = sorted(runs, key=lambda r: r['created_at'], reverse=True)
print(json.dumps({'runs': newest[:100], 'flows': flows, 'floor': floor['owners'][SID],
                  'ids': [r['run_id'] for r in sorted(runs, key=lambda r: r['created_at'])],
                  'finished': {'flows': test_run_flows.build(done, now=now),
                               'ids': [r['run_id'] for r in done]}}))
