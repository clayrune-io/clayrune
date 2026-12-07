"""One progress record per test flow (mc/test_run_flows.py)."""
from __future__ import annotations

from mc import test_run_flows as flows
from mc.test_run_store import TestRunStore

OWNER = 'owner-1'


def run(run_id, *, state='passed', parent=None, runner='node-script', created=100.0, **extra):
    counts = {k: 0 for k in ('pass', 'fail', 'skip', 'error', 'xfail', 'xpass')}
    return {'run_id': run_id, 'project_id': 'p', 'owner_session_id': OWNER, 'state': state,
            'parent_run_id': parent, 'runner': runner, 'unit': 'script', 'job_id': None,
            'selected_total': 1, 'completed': 0 if state == 'running' else 1, 'counts': counts,
            'capture': 'complete', 'latest_failures': [], 'failure_total': 0,
            'display_label': f'Smoke script {run_id}.mjs', 'created_at': created,
            'updated_at': created + 1, 'finished_at': None if state == 'running' else created + 1,
            **extra}


def parent(run_id, total, done, *, state='running', fail=0, job='job-1', created=100.0, **extra):
    counts = {'pass': done - fail, 'fail': fail, 'skip': 0, 'error': 0, 'xfail': 0, 'xpass': 0}
    return run(run_id, state=state, runner='launcher', created=created, job_id=job,
               display_label='Reported test commands',
               **{'selected_total': total, 'completed': done, 'counts': counts, **extra})


def kids(parent_id, n, *, start=0, state='passed'):
    return [run(f'{parent_id}-{i}', parent=parent_id, state=state, created=100.0 + i)
            for i in range(start, start + n)]


def test_two_parents_of_one_job_are_one_flow_with_summed_totals():
    records = [parent('a', 82, 82, state='passed', updated_at=400.0, finished_at=400.0),
               parent('b', 81, 3, created=401.0), *kids('a', 82), *kids('b', 3)]
    [flow] = flows.build(records, now=500.0, live_jobs={'job-1'})
    assert (flow['total'], flow['done'], flow['passed'], flow['failed']) == (163, 85, 85, 0)
    # Finished over selected across the flow, not the mean of 100% and 3%.
    assert flow['percent'] == 100 * 85 // 163 == 52
    assert [p['total'] for p in flow['parts']] == [82, 81]
    assert flow['part_index'] == 2 and flow['state'] == 'running' and flow['active']
    assert len(flow['run_ids']) == 2 + 85
    assert flow['elapsed_seconds'] == 400
    assert flow['eta_seconds'] == round(400 / 85 * 78)
    assert flow['waiting'] == 78


def test_failed_child_marks_the_flow_before_the_parent_reports_it():
    records = [parent('a', 5, 1), run('ok', parent='a'),
               run('bad', parent='a', state='failed'), run('now', parent='a', state='running')]
    [flow] = flows.build(records, now=200.0)
    assert flow['failed'] == 1 and flow['done'] == 2 and flow['state'] == 'running'
    assert [u['name'] for u in flow['failed_units']] == ['bad.mjs']
    assert [u['name'] for u in flow['running']] == ['now.mjs']
    assert flow['passed_units'] == ['ok.mjs']
    finished = [parent('a', 2, 2, state='passed'), run('bad', parent='a', state='failed')]
    assert flows.build(finished, now=200.0)[0]['state'] == 'failed'


def test_lost_parent_is_not_running():
    records = [parent('a', 10, 2, state='lost'), run('open', parent='a', state='running')]
    [flow] = flows.build(records, now=999.0)
    assert flow['state'] == 'lost' and not flow['active'] and flow['running'] == []
    assert flow['part_index'] is None and flow['not_run'] == 8 and flow['waiting'] == 0
    assert flow['eta_seconds'] is None and flow['elapsed_seconds'] == 1


def test_without_job_id_every_parent_is_its_own_flow():
    records = [parent('a', 1, 1, job=None), parent('b', 1, 1, job=None, created=200.0)]
    assert [f['flow_id'] for f in flows.build(records, now=300.0)] == ['b', 'a']


def test_same_job_id_under_another_owner_is_another_flow():
    records = [parent('a', 1, 1), parent('b', 1, 1, owner_session_id='x', created=200.0)]
    records[1]['owner_session_id'] = 'owner-2'
    assert len(flows.build(records, now=300.0)) == 2


def test_no_eta_from_too_few_finished_units_or_partial_capture():
    assert flows.build([parent('a', 10, 2)], now=200.0)[0]['eta_seconds'] is None
    [flow] = flows.build([parent('a', 10, 5, capture='partial')], now=200.0)
    assert flow['percent'] is None and flow['eta_seconds'] is None
    [flow] = flows.build([parent('a', 10, 5, selected_total=None)], now=200.0)
    assert flow['total'] is None and flow['percent'] is None


def test_finished_part_of_a_live_job_is_not_a_final_verdict():
    [flow] = flows.build([parent('a', 2, 2, state='passed')], now=300.0, live_jobs={'job-1'})
    assert flow['active'] and flow['job_running'] and flow['elapsed_seconds'] == 200


def test_runs_outside_a_launcher_flow_are_left_alone():
    assert flows.build([run('solo', runner='pytest')], now=1.0) == []


def _stored(store, *, parent_id=None, at=1.0, runner='launcher'):
    return store.create('p', observed_at=at, owner_session_id=OWNER, job_id='job-9', source='wrapper',
                        runner=runner, unit='script', parent_run_id=parent_id,
                        display_label='Node command 1')['run_id']


def _emit(store, run_id, seq, kind, payload):
    store.apply('p', run_id, dict(schema=1, run_id=run_id, producer_id='fixture', producer_seq=seq,
                                  observed_at=2.0 + seq, type=kind, payload=payload))


def test_read_rolls_up_a_real_store_and_names_node_scripts(tmp_path):
    store = TestRunStore(tmp_path)
    first, second = (_stored(store, at=at) for at in (1.0, 2.0))
    child = _stored(store, parent_id=first, runner='node-script', at=3.0)
    for run_id in (first, second, child):
        _emit(store, run_id, 1, 'collection', {'selected_total': 1, 'revision': 1})
    _emit(store, child, 2, 'unit_report', {'unit_id': 'desk-open.mjs', 'attempt': 1, 'phase': 'script',
                                           'outcome': 'fail', 'revision': 1, 'final': True})
    store.finish('p', child, state='failed', exit_code=1, observed_at=9.0)
    [flow] = flows.read(store, 'p', now=20.0)
    assert flow['total'] == 2 and flow['failed'] == 1
    assert [u['name'] for u in flow['failed_units']] == ['desk-open.mjs']
    assert flows.read(store, 'p', owner_session_id='someone-else') == []


def test_compact_drops_the_per_unit_lists():
    [flow] = flows.build([parent('a', 1, 1, state='passed'), *kids('a', 1)], now=1.0)
    assert {'run_ids', 'passed_units', 'failed_units'}.isdisjoint(flows.compact(flow))
