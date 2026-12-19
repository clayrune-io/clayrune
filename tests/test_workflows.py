"""Tests for the workflow builder runner + stores (mc/workflows.py,
mc/blueprints/workflow_routes.py). Spec: docs/WORKFLOW_BUILDER_SPEC.md,
MC-871 Revision 2, build order steps 1-3 (store, runner, validation).

R2 replaced the v1 tree-of-lists model (Paths nodes, `_next` pointers,
`current_step`) with a `nodes`+`edges` DAG (`_compile`/`format: 2`). Every
test below is EITHER a v1 test translated to the new node/edge shape with its
original intent intact, OR a new test for behaviour that only exists in the
DAG model (joins, skip-propagation, dominators, cycles). See the bottom of
this docstring for the map of what changed and why.

Determinism: patches `mc.workflows` module globals ONLY (never server.*) --
WORKFLOWS_PATH / WORKFLOW_RUNS_DIR point at tmp paths, `_dispatch_agent_internal`
is a recorder that never spawns a real agent, `_load_agent_log` is a fake in
front of a plain dict. Route-level tests go through `server.app.test_client()`
(registration + the agent-caller refusal need the real Flask routing), with
`mc.workflows`'s own globals patched the same way underneath.

WHAT CHANGED FROM v1, and why (so removals don't look accidental):
- `test_paths_without_otherwise_rejected` / `test_paths_with_empty_otherwise_is_valid`
  are REMOVED. R2-D6 retires the Paths node and makes "otherwise" an optional
  reserved edge label, not a mandatory authored key -- an unconnected outcome
  port is now a valid, deliberate terminal (never a validation error). Their
  intent survives as `test_unmatched_outcome_with_no_otherwise_edge_ends_the_branch`
  and the acceptance-mapping tests below.
- `test_paths_must_follow_an_agent_step` is REMOVED. That adjacency rule was
  intrinsic to the Paths node type, which no longer exists -- branching is now
  just conditional edges leaving any agent step, with no positional
  constraint to violate.
- Everywhere `current_step`/`last_step` were asserted, tests now assert on
  `frontier` and per-step `status` (`run['steps'][name]['status']`), since
  R2-D4 replaces the single current-step pointer with a frontier list.
- `test_unresolved_slot_fails_the_run_loudly` is split into
  `test_unknown_slot_reference_rejected_at_validation` (save-time, via the
  new R2-D5 dominator/existence check) and a direct unit test of
  `render_template`'s own check, which the dominator rule now makes
  unreachable end-to-end through `start_run` -- every node name valid enough
  to pass validation is pre-populated in `run['steps']` before any step
  dispatches, so the loud runtime failure is kept as a backstop (spec Q3
  says exactly that) rather than exercised by the CRUD/run path.
"""
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

UI_HEADERS = {'Origin': 'http://localhost:5199'}  # a real browser fetch always carries one


class _DispatchRecorder:
    """Stand-in for _dispatch_agent_internal: records calls, returns a fake
    session id per call, never spawns anything."""
    def __init__(self):
        self.calls = []
        self._n = 0

    def __call__(self, project_id, task, **kwargs):
        self._n += 1
        sid = f'sess-fake-{self._n:03d}'
        self.calls.append({'project_id': project_id, 'task': task, 'session_id': sid, **kwargs})
        return sid


def _agent(name, prompt='do the thing', project_id='p1', character='', outcomes=None, x=0, y=0):
    node = {'type': 'agent', 'name': name, 'project_id': project_id,
            'character': character, 'prompt': prompt, 'x': x, 'y': y}
    if outcomes:
        node['outcomes'] = outcomes
    return node


def _approval(name, options, x=0, y=0):
    return {'type': 'approval', 'name': name, 'options': options, 'x': x, 'y': y}


def _action(name, action, config=None, x=0, y=0):
    return {'type': 'action', 'name': name, 'action': action, 'config': config or {}, 'x': x, 'y': y}


def _wait(name, config, x=0, y=0):
    return {'type': 'wait', 'name': name, 'config': config, 'x': x, 'y': y}


def _edge(frm, to, when=None):
    e = {'from': frm, 'to': to}
    if when is not None:
        e['when'] = when
    return e


def _doc(name, nodes, edges=None, trigger=None):
    return {'name': name, 'trigger': trigger or {'type': 'manual'},
            'nodes': nodes, 'edges': edges or []}


@pytest.fixture()
def wf(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint + runs wire() on import)
    from mc import workflows as m
    from mc.blueprints import workflow_routes as wr

    monkeypatch.setattr(m, 'WORKFLOWS_PATH', tmp_path / 'workflows.json')
    monkeypatch.setattr(m, 'WORKFLOW_RUNS_DIR', tmp_path / 'workflow_runs')
    dispatch = _DispatchRecorder()
    monkeypatch.setattr(m, '_dispatch_agent_internal', dispatch)
    agent_logs = {}  # project_id -> list of entries
    monkeypatch.setattr(m, '_load_agent_log', lambda pid, **_kw: agent_logs.get(pid, []))
    # MC-995: workflow CRUD/decision/cancel also require the retyped dashboard
    # passcode (_require_human_passcode) on top of the Origin check this file
    # already exercises. This file's tests are about workflow CRUD/run
    # semantics, not the passcode gate itself — bypass it here and exercise
    # the real gate (missing/wrong/correct passcode, per route) in
    # tests/test_human_proof_guard.py instead.
    monkeypatch.setattr(wr, '_require_human_passcode', lambda data: None)

    class Ctx:
        pass
    c = Ctx()
    c.m = m
    c.dispatch = dispatch
    c.agent_logs = agent_logs
    c.client = server.app.test_client()
    server.app.config['TESTING'] = True
    return c


def _complete(wf_ctx, run, step_name, summary='done', status='idle'):
    """Fire the completion callback for the session dispatched at `step_name`."""
    sid = run['steps'][step_name]['session_id']
    pid = run['steps'][step_name]['project_id']
    wf_ctx.m.on_agent_step_complete(
        run_id=run['id'], step_name=step_name, project_id=pid,
        session_id=sid, status=status, summary=summary)


# ── store round-trip ──────────────────────────────────────────────────────────

def test_create_list_update_delete_roundtrip(wf):
    doc = _doc('Simple', [_agent('only')])
    record = wf.m.create_workflow(doc)
    assert record['id'].startswith('wf-')
    assert record['format'] == 2
    assert [w['id'] for w in wf.m.list_workflows()] == [record['id']]

    updated = wf.m.update_workflow(record['id'], _doc('Renamed', [_agent('only')]))
    assert updated['name'] == 'Renamed'
    assert wf.m.get_workflow(record['id'])['name'] == 'Renamed'

    assert wf.m.delete_workflow(record['id']) is True
    assert wf.m.get_workflow(record['id']) is None
    assert wf.m.delete_workflow(record['id']) is False

    # Definitions persisted to the tmp store, not data/projects.
    saved = json.loads(wf.m.WORKFLOWS_PATH.read_text(encoding='utf-8'))
    assert saved == []


def test_create_rejects_invalid_definition(wf):
    with pytest.raises(ValueError):
        wf.m.create_workflow(_doc('bad', []))


# DCW-W8: validate_workflow is documented "Never raises". Each of these used to
# raise TypeError/AttributeError instead, which the routes (they catch ValueError
# only) turned into a 500.
_MALFORMED_DOCS = {
    'definition is a list': [1],
    'outcomes hold an object': _doc('m', [_agent('a', outcomes=[{'x': 1}])]),
    'outcomes hold numbers': _doc('m', [_agent('a', outcomes=[1, 2])]),
    'outcomes is a string': _doc('m', [_agent('a', outcomes='yes')]),
    'prompt is a number': _doc('m', [{**_agent('a'), 'prompt': 7}]),
    'options hold an object': _doc('m', [_approval('g', [{'x': 1}])]),
    'options hold numbers': _doc('m', [_approval('g', [1, 2])]),
    'wait config is a list': _doc('m', [_wait('w', ['delay'])]),
    'action config is a list': _doc('m', [_action('x', 'journal_append', config=['item_id'])]),
    'edge from is an object': _doc('m', [_agent('a'), _agent('b')],
                                   edges=[{'from': {'n': 'a'}, 'to': 'b'}]),
    'edge to is a list': _doc('m', [_agent('a'), _agent('b')],
                              edges=[{'from': 'a', 'to': ['b']}]),
}


@pytest.mark.parametrize('label', sorted(_MALFORMED_DOCS))
def test_validate_reports_a_malformed_shape_instead_of_raising(wf, label):
    errors = wf.m.validate_workflow(_MALFORMED_DOCS[label])
    assert errors and all(isinstance(e, str) for e in errors)


def test_a_malformed_definition_is_a_400_not_a_500(wf, monkeypatch):
    monkeypatch.setattr(wf.m, '_model_review_findings', lambda doc: ([], None))  # no model call
    r = wf.client.post('/api/workflows', headers=UI_HEADERS,
                       json=_MALFORMED_DOCS['wait config is a list'])
    assert r.status_code == 400 and 'config' in r.get_json()['error']
    r = wf.client.post('/api/workflows/review', headers=UI_HEADERS,
                       json={'definition': _MALFORMED_DOCS['edge from is an object']})
    assert r.status_code == 200 and r.get_json()['errors']


# ── R2-D1: v1 -> v2 migration on read ────────────────────────────────────────

def test_v1_record_migrates_to_format2_on_read(wf):
    v1_record = {
        'id': 'wf-legacy1', 'name': 'legacy', 'description': '', 'enabled': True,
        'trigger': {'type': 'manual'},
        'steps': [
            {'type': 'agent', 'name': 'triage', 'project_id': 'p1', 'prompt': 'go'},
            {'type': 'paths', 'branches': {'worth_it': [
                {'type': 'agent', 'name': 'draft', 'project_id': 'p1', 'prompt': 'write'},
            ]}, 'otherwise': []},
        ],
        'created': 't', 'updated': 't',
    }
    wf.m.WORKFLOWS_PATH.parent.mkdir(parents=True, exist_ok=True)
    wf.m.WORKFLOWS_PATH.write_text(json.dumps([v1_record]), encoding='utf-8')

    migrated = wf.m.get_workflow('wf-legacy1')
    assert migrated['format'] == 2
    names = {n['name'] for n in migrated['nodes']}
    assert names == {'triage', 'draft'}
    triage = next(n for n in migrated['nodes'] if n['name'] == 'triage')
    assert triage['outcomes'] == ['worth_it']
    assert {'from': 'triage', 'to': 'draft', 'when': 'worth_it'} in migrated['edges']
    # Not rewritten to disk yet -- only on next save (R2-D1).
    on_disk = json.loads(wf.m.WORKFLOWS_PATH.read_text(encoding='utf-8'))
    assert 'format' not in on_disk[0]


# ── declared-vocabulary validation (R2-D6) ───────────────────────────────────

def test_unmatched_outcome_with_no_otherwise_edge_ends_the_branch(wf):
    """v1 required an explicit 'otherwise' branch key or validation failed
    (test_paths_without_otherwise_rejected, removed). R2-D6 makes this a
    non-error: an unconnected outcome port is a deliberate, visible stop, not
    a missing-config mistake."""
    doc = _doc('no-otherwise', [
        _agent('triage', outcomes=['worth_it']),
        _agent('draft'),
    ], edges=[_edge('triage', 'draft', 'worth_it')])
    assert wf.m.validate_workflow(doc) == []
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage', summary='no fenced block at all')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'
    assert run['steps']['draft']['status'] == 'skipped'
    assert len(wf.dispatch.calls) == 1  # draft never dispatched


def test_edge_referencing_undeclared_outcome_rejected(wf):
    doc = _doc('bad-outcome', [
        _agent('triage', outcomes=['worth_it']),
        _agent('draft'),
    ], edges=[_edge('triage', 'draft', 'not_declared')])
    errors = wf.m.validate_workflow(doc)
    assert any('not a declared outcome' in e for e in errors)


def test_reserved_otherwise_cannot_be_declared_as_a_real_outcome(wf):
    doc = _doc('bad', [_agent('triage', outcomes=['otherwise'])])
    errors = wf.m.validate_workflow(doc)
    assert any('reserved' in e for e in errors)


def test_action_step_cannot_have_conditional_outgoing_edges(wf):
    doc = _doc('bad', [
        _action('note', 'desk_harvest'),
        _agent('after'),
    ], edges=[_edge('note', 'after', 'some_label')])
    errors = wf.m.validate_workflow(doc)
    assert any('cannot have conditional outgoing edges' in e for e in errors)


# ── handoff substitution ──────────────────────────────────────────────────────

def test_prev_output_and_named_step_slot_substitution(wf):
    doc = _doc('chain', [
        _agent('first', prompt='first prompt'),
        _agent('second', prompt='use {{prev.output}} and {{steps.first.output}}'),
    ], edges=[_edge('first', 'second')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    assert run['frontier'] == []  # 'first' just left pending for running; 'second' not ready yet
    assert wf.dispatch.calls[0]['task'] == 'first prompt'

    _complete(wf, run, 'first', summary='FIRST OUTPUT')
    run = wf.m.get_run(run['id'])
    assert run['steps']['first']['output'] == 'FIRST OUTPUT'
    assert wf.dispatch.calls[1]['task'] == 'use FIRST OUTPUT and FIRST OUTPUT'

    _complete(wf, run, 'second', summary='SECOND OUTPUT')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'


def test_unknown_slot_reference_rejected_at_validation(wf):
    """R2-D5 moves this failure class earlier than v1's runtime-only check:
    an unknown step name is caught at save, before any prompt is ever
    rendered or dispatched."""
    doc = _doc('missing-slot', [_agent('only', prompt='needs {{steps.nope.output}}')])
    errors = wf.m.validate_workflow(doc)
    assert any("unknown step 'nope'" in e for e in errors)
    with pytest.raises(ValueError):
        wf.m.create_workflow(doc)
    assert wf.dispatch.calls == []  # never actually dispatched a fabricated prompt


def test_render_template_fails_loudly_on_an_unresolved_slot(wf):
    """Unit-level: render_template's own check (spec Q3) survives as the
    runtime backstop even though validate_workflow (R2-D5) now catches any
    unknown or non-dominating reference earlier, through every real code path
    a workflow can be run from -- so this is no longer reachable end-to-end
    via start_run, only directly."""
    with pytest.raises(ValueError, match='unresolved slot'):
        wf.m.render_template('needs {{steps.nope.output}}',
                             {'steps': {}, 'prev': {}, 'trigger': {}, 'run': {}})


def test_hyphenated_step_name_slot_renders_and_validates(wf):
    """Regression 2026-09-15 (apex_trader run-20ca7b13): step names come from
    agent type names like `us-stock-investor`. The slot regex had no `-`, so
    {{steps.us-stock-investor.output}} was never matched: not validated, not
    filled, and the email went out as the literal placeholder."""
    out = wf.m.render_template(
        'Report: {{steps.us-stock-investor.output}}',
        {'steps': {'us-stock-investor': {'output': 'FPS watch'}}, 'prev': {}, 'trigger': {}, 'run': {}})
    assert out == 'Report: FPS watch'
    doc = _doc('hyphen-ref', [_agent('only', prompt='needs {{steps.no-such-step.output}}')])
    errors = wf.m.validate_workflow(doc)
    assert any("unknown step 'no-such-step'" in e for e in errors)


def test_unsubstitutable_step_placeholder_is_refused(wf):
    """WB3 (MC-1179): {{steps.Review draft.output}} never matches _SLOT_RE, so the
    validator's loop never saw it and a draft created through the API (no client)
    saved fine, then ran with the literal placeholder in the agent's prompt."""
    doc = _doc('spaced-ref', [
        _agent('Review draft'),
        _agent('after', prompt='use {{steps.Review draft.output}}'),
    ], edges=[_edge('Review draft', 'after')])
    errors = wf.m.validate_workflow(doc)
    assert any("'after'" in e and '{{steps.Review draft.*}}' in e and 'never filled in' in e
               and 'letters, digits, "-" and "_" only' in e for e in errors), errors
    with pytest.raises(ValueError):
        wf.m.create_workflow(doc)


def test_legacy_spaced_step_name_with_no_reference_still_saves(wf):
    """The server has no step-name rule (WB3 keeps it that way): a workflow saved
    earlier with a space in a name must still save while nothing references it."""
    doc = _doc('legacy-spaced', [_agent('Review draft'), _agent('after', prompt='plain text')],
               edges=[_edge('Review draft', 'after')])
    assert wf.m.validate_workflow(doc) == []
    assert wf.m.create_workflow(doc)['id']


def test_hyphenated_step_reference_is_accepted(wf):
    doc = _doc('hyphen-ok', [
        _agent('agent-1'),
        _agent('after', prompt='use {{steps.agent-1.output}} and {{ steps.agent-1.summary }}'),
    ], edges=[_edge('agent-1', 'after')])
    assert wf.m.validate_workflow(doc) == []


def test_prev_slot_rejected_at_a_join(wf):
    """R2-D5: {{prev.output}} is only valid with exactly one parent."""
    doc = _doc('ambiguous-prev', [
        _agent('a'), _agent('b'),
        _agent('join', prompt='use {{prev.output}}'),
    ], edges=[_edge('a', 'join'), _edge('b', 'join')])
    errors = wf.m.validate_workflow(doc)
    assert any('ambiguous' in e for e in errors)


# ── branching: matched outcome, otherwise fallback ───────────────────────────

def test_branch_routes_on_declared_outcome(wf):
    doc = _doc('branchy', [
        _agent('triage', outcomes=['worth_it', 'nothing']),
        _agent('draft'),
    ], edges=[_edge('triage', 'draft', 'worth_it')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage',
              summary='```wf:result\n{"outcome": "worth_it", "summary": "yes"}\n```')
    run = wf.m.get_run(run['id'])
    assert run['steps']['draft']['status'] == 'running'  # dispatched in the same advance
    assert run['steps']['triage']['result']['outcome'] == 'worth_it'
    assert run['steps']['triage']['chosen_when'] == 'worth_it'
    # The raw fence must not leak forward into the handoff text.
    assert 'wf:result' not in run['steps']['triage']['output']


def test_unparseable_outcome_falls_back_to_otherwise(wf):
    doc = _doc('branchy2', [
        _agent('triage', outcomes=['worth_it']),
        _agent('draft'),
    ], edges=[_edge('triage', 'draft', 'worth_it')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage', summary='no fenced block here at all')
    run = wf.m.get_run(run['id'])
    assert run['steps']['triage']['chosen_when'] == 'otherwise'
    assert run['steps']['draft']['status'] == 'skipped'
    assert run['status'] == 'completed'


def test_nothing_branch_ends_without_a_hack(wf):
    """Acceptance mapping (spec): 'nothing worth saying produces nothing' is
    an unconnected outcome port, not special-cased runner logic."""
    doc = _doc('nothing-branch', [
        _agent('triage', outcomes=['nothing', 'worth_it']),
        _agent('draft'),
    ], edges=[_edge('triage', 'draft', 'worth_it')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage',
              summary='```wf:result\n{"outcome": "nothing"}\n```')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'
    assert run['steps']['draft']['status'] == 'skipped'
    assert len(wf.dispatch.calls) == 1  # 'draft' never dispatched


# ── R2-D2: join semantics + R2-D2 skip-propagation ───────────────────────────

def test_join_waits_for_all_parents_and_needs_one_completed(wf):
    doc = _doc('join', [
        _agent('a'), _agent('b'),
        _agent('join'),
    ], edges=[_edge('a', 'join'), _edge('b', 'join')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    # Execution is serial (R2-D4): only 'a' (first in stored node order) is
    # dispatched; 'b' stays pending-but-ready, held in the frontier.
    assert run['frontier'] == ['b']
    assert run['steps']['a']['status'] == 'running'
    assert run['steps']['b']['status'] == 'pending'
    assert len(wf.dispatch.calls) == 1

    _complete(wf, run, 'a', summary='done')
    run = wf.m.get_run(run['id'])
    assert run['steps']['join']['status'] == 'pending'  # b's edge still 'unknown'
    assert run['steps']['b']['status'] == 'running'  # dispatched next
    assert len(wf.dispatch.calls) == 2

    _complete(wf, run, 'b', summary='done')
    run = wf.m.get_run(run['id'])
    # Both parents now terminal (both completed) -- join is ready and
    # dispatched in this same advance.
    assert run['steps']['join']['status'] == 'running'
    assert len(wf.dispatch.calls) == 3

    _complete(wf, run, 'join', summary='done')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'


def test_skip_propagates_through_a_join(wf):
    doc = _doc('skip-join', [
        _agent('triage', outcomes=['worth_drafting', 'nothing']),
        _agent('draft'),
        _agent('log_nothing'),
        _agent('measure'),
    ], edges=[
        _edge('triage', 'draft', 'worth_drafting'),
        _edge('triage', 'log_nothing', 'nothing'),
        _edge('draft', 'measure'),
        _edge('log_nothing', 'measure'),
    ])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage',
              summary='```wf:result\n{"outcome": "worth_drafting"}\n```')
    run = wf.m.get_run(run['id'])
    # log_nothing's only parent edge (triage --nothing-->) is dead -> skipped
    # immediately, before draft even finishes.
    assert run['steps']['log_nothing']['status'] == 'skipped'
    assert run['steps']['measure']['status'] == 'pending'  # draft parent still open

    _complete(wf, run, 'draft', summary='drafted')
    run = wf.m.get_run(run['id'])
    # measure's join is satisfied: draft completed (taken), log_nothing
    # skipped -- every parent terminal, at least one completed -- so measure
    # is dispatched in this same advance.
    assert run['steps']['measure']['status'] == 'running'

    _complete(wf, run, 'measure', summary='measured')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'


def test_node_whose_parents_all_skip_is_itself_skipped(wf):
    doc = _doc('cascade-skip', [
        _agent('triage', outcomes=['worth_drafting', 'nothing']),
        _agent('draft'),
        _agent('log_nothing'),
        _agent('after_log'),
    ], edges=[
        _edge('triage', 'draft', 'worth_drafting'),
        _edge('triage', 'log_nothing', 'nothing'),
        _edge('log_nothing', 'after_log'),
    ])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'triage',
              summary='```wf:result\n{"outcome": "worth_drafting"}\n```')
    run = wf.m.get_run(run['id'])
    assert run['steps']['log_nothing']['status'] == 'skipped'
    assert run['steps']['after_log']['status'] == 'skipped'  # cascaded in one pass

    _complete(wf, run, 'draft', summary='drafted')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'
    assert len(wf.dispatch.calls) == 2  # triage, draft -- never log_nothing/after_log


# ── R2-D3: cycle refusal (save-time + run-time layers; the third, at-connect,
#    is a canvas concern out of scope for this backend-only pass) ───────────

def test_cycle_rejected_at_save(wf):
    doc = _doc('cyclic', [_agent('a'), _agent('b')],
              edges=[_edge('a', 'b'), _edge('b', 'a')])
    errors = wf.m.validate_workflow(doc)
    assert any('cycle' in e for e in errors)
    with pytest.raises(ValueError):
        wf.m.create_workflow(doc)


def test_cycle_rejected_at_run_time_on_a_hand_edited_store_file(wf):
    """A cycle written directly to the store file (bypassing create/update's
    validate_workflow call) must still be refused -- at run start, loudly,
    not silently hang the runner."""
    cyclic_record = {
        'id': 'wf-cyclic1', 'name': 'cyclic', 'description': '', 'enabled': True,
        'trigger': {'type': 'manual'}, 'format': 2,
        'nodes': [_agent('a'), _agent('b')],
        'edges': [_edge('a', 'b'), _edge('b', 'a')],
        'created': 't', 'updated': 't',
    }
    wf.m.WORKFLOWS_PATH.parent.mkdir(parents=True, exist_ok=True)
    wf.m.WORKFLOWS_PATH.write_text(json.dumps([cyclic_record]), encoding='utf-8')
    assert wf.m.get_workflow('wf-cyclic1') is not None  # really stored, unvalidated
    with pytest.raises(ValueError):
        wf.m.start_run('wf-cyclic1')
    assert wf.dispatch.calls == []


# ── R2-D5: dominator rule ─────────────────────────────────────────────────────

def test_dominator_rule_accepts_a_sole_ancestor(wf):
    doc = _doc('ok-dom', [
        _agent('triage'),
        _agent('draft', prompt='use {{steps.triage.output}}'),
    ], edges=[_edge('triage', 'draft')])
    assert wf.m.validate_workflow(doc) == []


def test_dominator_rule_rejects_a_non_dominating_ancestor(wf):
    """Once 'draft' gains a second parent that doesn't route through
    'triage', triage no longer dominates draft -- the reference must be
    refused, not silently allowed to resolve on some runs and not others."""
    doc = _doc('bad-dom', [
        _agent('triage'), _agent('other'),
        _agent('draft', prompt='use {{steps.triage.output}}'),
    ], edges=[_edge('triage', 'draft'), _edge('other', 'draft')])
    errors = wf.m.validate_workflow(doc)
    assert any('does not dominate' in e for e in errors)


def test_dominator_rule_rejects_self_reference(wf):
    doc = _doc('self-ref', [_agent('a', prompt='use {{steps.a.output}}')])
    errors = wf.m.validate_workflow(doc)
    assert any('cannot reference its own output' in e for e in errors)


# ── approval gate ─────────────────────────────────────────────────────────────

def test_approval_gate_parks_and_decision_routes_like_a_branch(wf):
    doc = _doc('gated', [
        _approval('gate', options=['release', 'push back']),
        _agent('publish'),
    ], edges=[_edge('gate', 'publish', 'release')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'
    assert run['steps']['gate']['status'] == 'waiting'

    run = wf.m.resolve_decision(run['id'], 'release')
    assert run['status'] == 'running'  # publish dispatched, awaiting its own completion
    assert run['steps']['publish']['status'] == 'running'
    assert wf.dispatch.calls[-1]['project_id'] == 'p1'

    _complete(wf, run, 'publish', summary='published')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed'


def test_approval_gate_push_back_branch_skips_the_release_branch(wf):
    doc = _doc('gated-pb', [
        _approval('gate', options=['release', 'push back']),
        _agent('publish'),
        _agent('rework'),
    ], edges=[_edge('gate', 'publish', 'release'), _edge('gate', 'rework', 'push back')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.resolve_decision(run['id'], 'push back')
    assert run['steps']['publish']['status'] == 'skipped'
    assert run['steps']['rework']['status'] == 'running'


def test_approval_gate_rejects_choice_outside_options(wf):
    doc = _doc('gated2', [_approval('gate', options=['release'])])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    with pytest.raises(ValueError):
        wf.m.resolve_decision(run['id'], 'not-an-option')


def test_approval_options_reject_reserved_otherwise(wf):
    doc = _doc('bad-opt', [_approval('gate', options=['otherwise'])])
    errors = wf.m.validate_workflow(doc)
    assert any('reserved' in e for e in errors)


# ── wait ──────────────────────────────────────────────────────────────────────
#
# The runner never sleeps a real thread for a wait (mc/workflows.py's `t ==
# 'wait'` branch in `_advance_run`) -- it parks the whole run `waiting` with a
# `resume_at` timestamp, same shape as an approval gate, and only
# `resume_due_waits()` (polled by the scheduler's existing 30s tick) ever
# resolves one. These tests freeze `mc.workflows.datetime` rather than
# sleeping in real time to exercise "not due yet" vs "due".

from datetime import datetime as _real_datetime, timedelta as _real_timedelta, timezone as _real_timezone


class _FrozenDatetime(_real_datetime):
    _now = _real_datetime.now(_real_timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls._now


def test_wait_delay_rejects_non_positive_minutes(wf):
    doc = _doc('bad-wait-minutes', [_wait('w', {'mode': 'delay', 'minutes': 0})])
    errors = wf.m.validate_workflow(doc)
    assert any('positive number of minutes' in e for e in errors)


def test_wait_until_rejects_unparseable_at(wf):
    doc = _doc('bad-wait-at', [_wait('w', {'mode': 'until', 'at': 'not-a-date'})])
    errors = wf.m.validate_workflow(doc)
    assert any('unparseable' in e for e in errors)


def test_wait_rejects_unknown_mode(wf):
    doc = _doc('bad-wait-mode', [_wait('w', {'mode': 'forever'})])
    errors = wf.m.validate_workflow(doc)
    assert any('config.mode must be one of' in e for e in errors)


def test_wait_step_cannot_have_conditional_outgoing_edges(wf):
    doc = _doc('wait-cond', [
        _wait('w', {'mode': 'delay', 'minutes': 5}),
        _agent('after'),
    ], edges=[_edge('w', 'after', 'somelabel')])
    errors = wf.m.validate_workflow(doc)
    assert any('cannot have conditional outgoing edges' in e for e in errors)


def test_wait_delay_parks_run_and_is_not_due_immediately(wf):
    doc = wf.m.create_workflow(_doc('wait-delay', [
        _wait('w', {'mode': 'delay', 'minutes': 30}), _agent('after'),
    ], edges=[_edge('w', 'after')]))
    run = wf.m.start_run(doc['id'])
    assert run['status'] == 'waiting'
    assert run['steps']['w']['status'] == 'waiting'
    assert 'resume_at' in run['steps']['w']

    resumed = wf.m.resume_due_waits()
    assert resumed == 0
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'  # untouched -- not due for 30 minutes


def test_wait_delay_resumes_once_due_and_dispatches_the_next_step(wf, monkeypatch):
    doc = wf.m.create_workflow(_doc('wait-delay-due', [
        _wait('w', {'mode': 'delay', 'minutes': 30}), _agent('after'),
    ], edges=[_edge('w', 'after')]))
    run = wf.m.start_run(doc['id'])

    monkeypatch.setattr(wf.m, 'datetime', _FrozenDatetime)
    _FrozenDatetime._now = _real_datetime.now(_real_timezone.utc) + _real_timedelta(minutes=31)
    resumed = wf.m.resume_due_waits()
    assert resumed == 1

    run = wf.m.get_run(run['id'])
    assert run['steps']['w']['status'] == 'completed'
    assert run['steps']['after']['status'] == 'running'  # dispatched in the same advance
    assert run['status'] == 'running'


def test_wait_until_a_past_timestamp_is_due_immediately(wf):
    past = (_real_datetime.now(_real_timezone.utc) - _real_timedelta(minutes=1)).isoformat().replace('+00:00', 'Z')
    doc = wf.m.create_workflow(_doc('wait-until-past', [
        _wait('w', {'mode': 'until', 'at': past}), _agent('after'),
    ], edges=[_edge('w', 'after')]))
    run = wf.m.start_run(doc['id'])
    assert run['status'] == 'waiting'

    resumed = wf.m.resume_due_waits()
    assert resumed == 1
    run = wf.m.get_run(run['id'])
    assert run['steps']['after']['status'] == 'running'


def test_resume_due_waits_ignores_an_approval_gate(wf):
    """An approval gate is also `status: 'waiting'` -- resume_due_waits must
    only ever touch a step that actually has a `resume_at` (a wait), never
    auto-answer a human decision (the runtime half of the authority guard,
    mc/workflows.py module docstring)."""
    doc = wf.m.create_workflow(_doc('wait-vs-approval', [_approval('gate', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    resumed = wf.m.resume_due_waits()
    assert resumed == 0
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'
    assert run['steps']['gate']['status'] == 'waiting'


def test_adoption_leaves_a_waiting_wait_run_untouched(wf):
    doc = wf.m.create_workflow(_doc('adopt-wait2', [_wait('w', {'mode': 'delay', 'minutes': 30})]))
    run = wf.m.start_run(doc['id'])
    assert run['status'] == 'waiting'
    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'  # untouched, same as an approval gate


# ── one-live-run-per-workflow ─────────────────────────────────────────────────

def test_one_live_run_per_workflow(wf):
    doc = _doc('busy', [_agent('only')])
    record = wf.m.create_workflow(doc)
    wf.m.start_run(record['id'])
    with pytest.raises(RuntimeError):
        wf.m.start_run(record['id'])


def test_run_now_route_returns_409_when_busy(wf):
    doc = wf.m.create_workflow(_doc('busy2', [_agent('only')]))
    r1 = wf.client.post(f"/api/workflows/{doc['id']}/run", headers=UI_HEADERS)
    assert r1.status_code == 200
    r2 = wf.client.post(f"/api/workflows/{doc['id']}/run", headers=UI_HEADERS)
    assert r2.status_code == 409


# ── Clayrune action node ──────────────────────────────────────────────────────

def test_action_step_runs_synchronously_then_continues(wf, monkeypatch):
    calls = []

    def fake_http(method, path, payload=None):
        calls.append((method, path, payload))
        return {'ok': True, 'item': {'key': 'MC-99'}}

    monkeypatch.setattr(wf.m, '_http_json', fake_http)
    doc = _doc('with-action', [
        _action('note', 'backlog_create', config={'project_id': 'p1', 'text': 'hi'}),
        _agent('after'),
    ], edges=[_edge('note', 'after')])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert calls and calls[0][0] == 'POST' and calls[0][1] == '/api/project/p1/backlog'
    assert run['steps']['note']['status'] == 'completed'
    assert run['steps']['after']['status'] == 'running'  # advanced past the action, dispatched
    assert run['frontier'] == []


def test_action_result_is_saved_before_the_next_step_starts(wf, monkeypatch):
    """DCW-W7: an action's side effect used to happen before its result reached
    disk. A crash on the way to the next step left it 'pending', and restart
    adoption re-ran it: a second backlog item, a second operator mail."""
    monkeypatch.setattr(wf.m, '_http_json',
                        lambda method, path, payload=None: {'item': {'key': 'MC-99'}})
    real = wf.m._execute_action
    on_disk = []

    def second_action_dies(run, node, workflow=None):
        if node['name'] == 'second':
            # What a restart would find for the step that already ran.
            on_disk.append(wf.m._read_run(run['id'])['steps']['first']['status'])
            raise RuntimeError('the process died here')
        return real(run, node, workflow)

    monkeypatch.setattr(wf.m, '_execute_action', second_action_dies)
    record = wf.m.create_workflow(_doc('two-actions', [
        _action('first', 'backlog_create', config={'project_id': 'p1', 'text': 'hi'}),
        _action('second', 'backlog_create', config={'project_id': 'p1', 'text': 'again'}),
    ], edges=[_edge('first', 'second')]))
    with pytest.raises(RuntimeError):
        wf.m.start_run(record['id'])
    assert on_disk == ['completed']


def test_unknown_action_rejected_at_validation(wf):
    doc = _doc('bad-action', [_action('x', 'send_email')])
    errors = wf.m.validate_workflow(doc)
    assert any('must be one of' in e for e in errors)


# ── R3-1's three new verbs: journal_append, notify_operator, restore_point_create ──

def test_journal_append_writes_a_dated_entry_and_reuses_the_file(wf, tmp_path, monkeypatch):
    journal_dir = tmp_path / '_journal'
    monkeypatch.setattr(wf.m, '_JOURNAL_DIR', journal_dir)
    doc = _doc('journal', [
        _action('log', 'journal_append', config={'item_id': 'MC-1', 'title': 'thing', 'text': 'first run'}),
    ])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert run['steps']['log']['status'] == 'completed'
    files = list(journal_dir.glob('MC-1-*.md'))
    assert len(files) == 1
    content = files[0].read_text(encoding='utf-8')
    assert 'first run' in content

    # A second run with the same item_id appends to the SAME file rather than
    # creating a second one under a different slug.
    run2 = wf.m.start_run(record['id'])
    run2 = wf.m.get_run(run2['id'])
    assert run2['steps']['log']['status'] == 'completed'
    assert len(list(journal_dir.glob('MC-1-*.md'))) == 1
    content2 = files[0].read_text(encoding='utf-8')
    assert content2.count('### ') == 2


def test_journal_append_requires_item_id_and_text(wf, tmp_path, monkeypatch):
    monkeypatch.setattr(wf.m, '_JOURNAL_DIR', tmp_path / '_journal')
    doc = _doc('journal-bad', [_action('log', 'journal_append', config={'item_id': 'MC-2'})])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'failed'
    assert run['steps']['log']['status'] == 'failed'


def test_notify_operator_sends_no_recipient_argument(wf, monkeypatch):
    """The whole reason this verb is on the allowlist while mail_send is
    refused: the recipient is fixed server-side and never an authorable node
    parameter. Assert the mailer subprocess is invoked with no --to/--cc/
    --recipient flag, however the config tries to smuggle one in."""
    calls = []

    class FakeCompleted:
        returncode = 0
        stdout = ''
        stderr = ''

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return FakeCompleted()

    monkeypatch.setenv('MC_LIVE_MAIL_TESTS', '1')  # exercise the real send path
    import subprocess as _sp
    monkeypatch.setattr(_sp, 'run', fake_run)

    doc = _doc('notify', [
        # Even if an author stuffs a 'to' key into config, the runner must
        # never forward it -- notify_operator's config schema has no
        # recipient field, and the implementation must not invent one.
        _action('ping', 'notify_operator', config={'message': 'hello Ron', 'to': 'someone@else.com'}),
    ])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert run['steps']['ping']['status'] == 'completed'
    assert calls, 'expected the mailer subprocess to be invoked'
    cmd = calls[0]
    assert '--to' not in cmd and '--cc' not in cmd and '--recipient' not in cmd
    assert 'someone@else.com' not in cmd
    assert '--subject' in cmd and '--body-file' in cmd


def test_notify_operator_suppressed_under_pytest_by_default(wf):
    """Precedent: _notify_approval_waiting is gated on PYTEST_CURRENT_TEST so
    the suite itself never sends real mail. notify_operator must be gated the
    same way -- this test runs WITHOUT MC_LIVE_MAIL_TESTS set, so it must not
    shell out at all, and the step must still complete."""
    doc = _doc('notify-quiet', [_action('ping', 'notify_operator', config={'message': 'hi'})])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert run['steps']['ping']['status'] == 'completed'


def test_restore_point_create_posts_to_backup_route(wf, monkeypatch):
    calls = []

    def fake_http(method, path, payload=None):
        calls.append((method, path, payload))
        return {'snap_id': 'snap-001'}

    monkeypatch.setattr(wf.m, '_http_json', fake_http)
    doc = _doc('snapshot', [
        _action('snap', 'restore_point_create', config={'project_id': 'p1', 'label': 'pre-run'}),
    ])
    record = wf.m.create_workflow(doc)
    run = wf.m.start_run(record['id'])
    run = wf.m.get_run(run['id'])
    assert calls and calls[0][0] == 'POST' and calls[0][1] == '/api/backup/restore-point/p1'
    assert calls[0][2] == {'label': 'pre-run'}
    assert run['steps']['snap']['status'] == 'completed'
    assert 'snap-001' in run['steps']['snap']['output']


# ── restart adoption (fail-closed) ───────────────────────────────────────────

def test_adoption_advances_a_confirmed_completed_child(wf):
    doc = wf.m.create_workflow(_doc('adopt-ok', [_agent('first'), _agent('second')],
                                    edges=[_edge('first', 'second')]))
    run = wf.m.start_run(doc['id'])
    sid = run['steps']['first']['session_id']
    wf.agent_logs['p1'] = [{'session_id': sid, 'status': 'completed', 'summary': 'FIRST DONE'}]

    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['steps']['second']['status'] == 'running'  # dispatched in the same advance
    assert run['steps']['first']['output'] == 'FIRST DONE'


def test_adoption_marks_interrupted_when_unconfirmed(wf):
    doc = wf.m.create_workflow(_doc('adopt-bad', [_agent('only')]))
    run = wf.m.start_run(doc['id'])
    sid = run['steps']['only']['session_id']
    # Orphaned pending row: reconcile flips it to 'interrupted' at boot, which
    # means "we don't know what happened" -- NOT a confirmation of success.
    wf.agent_logs['p1'] = [{'session_id': sid, 'status': 'interrupted', 'summary': ''}]

    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'interrupted'


def test_adoption_leaves_waiting_runs_untouched(wf):
    doc = wf.m.create_workflow(_doc('adopt-wait', [_approval('gate', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'
    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'  # untouched


def test_adoption_on_a_diamond_graph_advances_past_the_confirmed_root(wf):
    """Restart adoption 'on a graph', not just a linear chain: two roots feed
    a join. Only one can be `running` at restart time (R2-D4, serial
    execution) -- adoption confirms that one and lets the frontier
    recompute, which correctly still shows the other still-pending root."""
    doc = wf.m.create_workflow(_doc('adopt-diamond', [
        _agent('a'), _agent('b'), _agent('join'),
    ], edges=[_edge('a', 'join'), _edge('b', 'join')]))
    run = wf.m.start_run(doc['id'])
    running_name = next(n for n, st in run['steps'].items() if st['status'] == 'running')
    sid = run['steps'][running_name]['session_id']
    wf.agent_logs['p1'] = [{'session_id': sid, 'status': 'completed', 'summary': 'done'}]

    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['steps'][running_name]['status'] == 'completed'
    other = 'a' if running_name == 'b' else 'b'
    assert run['steps'][other]['status'] == 'running'  # dispatched by the post-adoption advance
    assert run['steps']['join']['status'] == 'pending'


# ── route-level: agent-caller refusal on CRUD + decision ─────────────────────

def test_get_workflows_open_to_everyone(wf):
    resp = wf.client.get('/api/workflows')  # no Origin header at all
    assert resp.status_code == 200


def test_create_workflow_refused_without_origin_header(wf):
    """Simulates an agent's Bash/curl call: no Origin header, no way to
    self-report around the gate (unlike agent_dispatch's source/client)."""
    resp = wf.client.post('/api/workflows', json=_doc('x', [_agent('only')]))
    assert resp.status_code == 403
    assert wf.m.list_workflows() == []  # nothing was created


def test_create_workflow_succeeds_with_origin_header(wf):
    resp = wf.client.post('/api/workflows', headers=UI_HEADERS, json=_doc('x', [_agent('only')]))
    assert resp.status_code == 200
    assert len(wf.m.list_workflows()) == 1


def test_update_and_delete_workflow_refused_without_origin_header(wf):
    doc = wf.m.create_workflow(_doc('x', [_agent('only')]))
    r1 = wf.client.put(f"/api/workflows/{doc['id']}", json={'name': 'y'})
    assert r1.status_code == 403
    r2 = wf.client.delete(f"/api/workflows/{doc['id']}")
    assert r2.status_code == 403
    assert wf.m.get_workflow(doc['id'])['name'] == 'x'  # unchanged


def test_decision_refused_without_origin_header(wf):
    doc = wf.m.create_workflow(_doc('gated', [_approval('gate', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    resp = wf.client.post(f"/api/workflow-runs/{run['id']}/decision", json={'choice': 'go'})
    assert resp.status_code == 403
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting'  # the gate was NOT auto-answered


def test_decision_succeeds_with_origin_header(wf):
    doc = wf.m.create_workflow(_doc('gated', [_approval('gate', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    resp = wf.client.post(f"/api/workflow-runs/{run['id']}/decision",
                          headers=UI_HEADERS, json={'choice': 'go'})
    assert resp.status_code == 200
    assert resp.get_json()['run']['status'] == 'completed'


def test_decision_naming_a_step_that_is_not_waiting_is_refused(wf):
    """Two gates with the same options: an answer meant for the first must not
    land on the second (the run panel sends the step the person was reading)."""
    doc = wf.m.create_workflow(_doc('twice', [
        _approval('first', options=['go']), _approval('second', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    url = f"/api/workflow-runs/{run['id']}/decision"
    ok = wf.client.post(url, headers=UI_HEADERS, json={'choice': 'go', 'step': 'first'})
    assert ok.status_code == 200
    late = wf.client.post(url, headers=UI_HEADERS, json={'choice': 'go', 'step': 'first'})
    assert late.status_code == 400
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'waiting' and run['steps']['second']['status'] == 'waiting'


def test_run_endpoint_refused_for_agent_callers_and_open_to_human_ones(wf, monkeypatch):
    """MC-1188 (was `test_run_endpoint_not_gated_for_agent_callers`, which pinned
    the opposite): a run dispatches tooled agents, so an agent may not start one.
    The gate is Origin + managed-agent attribution, no passcode."""
    from mc import caller_attribution as ca
    monkeypatch.setattr(ca, 'attribute_caller', lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED))
    doc = wf.m.create_workflow(_doc('runnable', [_agent('only')]))
    url = f"/api/workflows/{doc['id']}/run"

    assert wf.client.post(url).status_code == 403                      # no Origin
    monkeypatch.setattr(ca, 'attribute_caller',
                        lambda *a, **k: ca.Attribution(ca.ATTRIBUTED, session_id='s', pid=1))
    assert wf.client.post(url, headers=UI_HEADERS).status_code == 403  # Origin, but a managed agent
    assert wf.m.list_runs(doc['id']) == [] and wf.dispatch.calls == []

    monkeypatch.setattr(ca, 'attribute_caller', lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED))
    ok = wf.client.post(url, headers=UI_HEADERS)                       # browser, no passcode in the body
    assert ok.status_code == 200
    assert len(wf.dispatch.calls) == 1


def test_a_definition_with_no_enabled_key_does_not_start(wf):
    """MC-1188: a record written around the human routes (no `enabled` key)
    reads as disabled; create_workflow always writes the key explicitly."""
    doc = wf.m.create_workflow(_doc('written-directly', [_agent('only')]))
    assert doc['enabled'] is True
    records = json.loads(wf.m.WORKFLOWS_PATH.read_text(encoding='utf-8'))
    for r in records:
        r.pop('enabled', None)
    wf.m.WORKFLOWS_PATH.write_text(json.dumps(records), encoding='utf-8')
    with pytest.raises(ValueError, match='disabled'):
        wf.m.start_run(doc['id'])
    resp = wf.client.post(f"/api/workflows/{doc['id']}/run", headers=UI_HEADERS)
    assert resp.status_code == 400
    assert wf.dispatch.calls == []


# ── run snapshot: editing a workflow affects FUTURE runs only (run-42a3f2aa) ─

def test_run_advances_against_its_snapshot_after_a_downstream_rename(wf, monkeypatch):
    """Incident 2026-09-12: the email step was renamed `action-2` -> `Send
    email` while the agent step was still out. Advancing against the LIVE
    definition looks for a step the run never had. The run must finish on the
    definition it started with, sending through the ORIGINAL step."""
    sent = []
    monkeypatch.setattr(wf.m, '_send_operator_notification',
                        lambda subject, body, **kwargs: (sent.append((subject, body)) or (True, 'recorded')))
    doc = wf.m.create_workflow(_doc('Check US stocks', [
        _agent('us-stock-investor'),
        _action('action-2', 'notify_operator', config={'message': '{{prev.output}}'}),
    ], edges=[_edge('us-stock-investor', 'action-2')]))
    run = wf.m.start_run(doc['id'])
    assert run['definition']['nodes'][1]['name'] == 'action-2'

    live = wf.m.get_workflow(doc['id'])
    live['nodes'][1]['name'] = 'Send email'
    live['edges'] = [_edge('us-stock-investor', 'Send email')]
    wf.m.update_workflow(doc['id'], live)
    assert [n['name'] for n in wf.m.get_workflow(doc['id'])['nodes']] == ['us-stock-investor', 'Send email']

    _complete(wf, run, 'us-stock-investor', summary='HPE leads')
    run = wf.m.get_run(run['id'])
    assert run['status'] == 'completed', run
    assert run['steps']['action-2']['status'] == 'completed'
    assert 'Send email' not in run['steps']
    assert len(sent) == 1
    assert sent[0][0].endswith('action-2') and sent[0][1] == 'HPE leads'


def test_a_new_run_uses_the_edited_definition(wf):
    doc = wf.m.create_workflow(_doc('edit-then-run', [_agent('first')]))
    r1 = wf.m.start_run(doc['id'])
    _complete(wf, r1, 'first')
    live = wf.m.get_workflow(doc['id'])
    live['nodes'][0]['name'] = 'renamed'
    wf.m.update_workflow(doc['id'], live)
    r2 = wf.m.start_run(doc['id'])
    assert list(r2['steps']) == ['renamed']
    assert r2['definition']['nodes'][0]['name'] == 'renamed'


def test_pre_snapshot_run_falls_back_to_the_live_definition(wf):
    """A run file written before `definition` existed still advances."""
    doc = wf.m.create_workflow(_doc('legacy', [_agent('first'), _agent('second')],
                                    edges=[_edge('first', 'second')]))
    run = wf.m.start_run(doc['id'])
    raw = wf.m.get_run(run['id'])
    raw.pop('definition')
    wf.m._write_run(raw)
    _complete(wf, raw, 'first')
    assert wf.m.get_run(run['id'])['steps']['second']['status'] == 'running'


def test_adoption_advances_against_the_snapshot(wf):
    doc = wf.m.create_workflow(_doc('adopt-snap', [_agent('first'), _agent('second')],
                                    edges=[_edge('first', 'second')]))
    run = wf.m.start_run(doc['id'])
    live = wf.m.get_workflow(doc['id'])
    live['nodes'][1]['name'] = 'second-renamed'
    live['edges'] = [_edge('first', 'second-renamed')]
    wf.m.update_workflow(doc['id'], live)
    sid = run['steps']['first']['session_id']
    wf.agent_logs['p1'] = [{'session_id': sid, 'status': 'completed', 'summary': 'ok'}]
    wf.m.adopt_on_startup()
    run = wf.m.get_run(run['id'])
    assert run['steps']['second']['status'] == 'running'


# ── cancel ────────────────────────────────────────────────────────────────────

def test_cancel_unbricks_the_workflow_and_ignores_a_late_completion(wf):
    doc = wf.m.create_workflow(_doc('stuck', [_agent('only'), _agent('after')],
                                    edges=[_edge('only', 'after')]))
    run = wf.m.start_run(doc['id'])
    with pytest.raises(RuntimeError):
        wf.m.start_run(doc['id'])  # bricked while live

    resp = wf.client.post(f"/api/workflow-runs/{run['id']}/cancel", headers=UI_HEADERS)
    assert resp.status_code == 200
    body = resp.get_json()['run']
    assert body['status'] == 'cancelled'
    assert body['steps']['only']['status'] == 'cancelled'
    assert body['left_running'] == [{'step': 'only', 'project_id': 'p1',
                                     'session_id': run['steps']['only']['session_id']}]

    n_dispatched = len(wf.dispatch.calls)
    _complete(wf, run, 'only')  # the agent finishes after the cancel
    after = wf.m.get_run(run['id'])
    assert after['status'] == 'cancelled'
    assert after['steps']['after']['status'] == 'pending'
    assert len(wf.dispatch.calls) == n_dispatched  # nothing further dispatched

    assert wf.m.start_run(doc['id'])['status'] == 'running'  # un-bricked


def test_cancel_a_waiting_run(wf):
    doc = wf.m.create_workflow(_doc('gated-cancel', [_approval('gate', options=['go'])]))
    run = wf.m.start_run(doc['id'])
    resp = wf.client.post(f"/api/workflow-runs/{run['id']}/cancel", headers=UI_HEADERS)
    assert resp.status_code == 200
    assert wf.m.get_run(run['id'])['status'] == 'cancelled'
    r2 = wf.client.post(f"/api/workflow-runs/{run['id']}/decision",
                        headers=UI_HEADERS, json={'choice': 'go'})
    assert r2.status_code == 400  # a cancelled gate cannot be answered


def test_cancel_refused_without_origin_header(wf):
    doc = wf.m.create_workflow(_doc('no-agent-cancel', [_agent('only')]))
    run = wf.m.start_run(doc['id'])
    resp = wf.client.post(f"/api/workflow-runs/{run['id']}/cancel")
    assert resp.status_code == 403
    assert wf.m.get_run(run['id'])['status'] == 'running'


def test_cancel_a_finished_or_missing_run(wf):
    doc = wf.m.create_workflow(_doc('done-cancel', [_agent('only')]))
    run = wf.m.start_run(doc['id'])
    _complete(wf, run, 'only')
    r1 = wf.client.post(f"/api/workflow-runs/{run['id']}/cancel", headers=UI_HEADERS)
    assert r1.status_code == 409
    r2 = wf.client.post('/api/workflow-runs/run-nope/cancel', headers=UI_HEADERS)
    assert r2.status_code == 404


# ── engine pin (model/effort) on an agent step ───────────────────────────────
#
# Live pass 2026-09-19 (run 0919101220, workflow cell): both steps asked for
# 'claude-sonnet-5' and ran 'claude-opus-5'. A node had no model field and
# _dispatch_step never passed one, so every step silently ran the project
# default.

def test_agent_step_model_pin_reaches_dispatch(wf):
    first = _agent('first')
    first.update(model='claude-sonnet-5', effort='low')
    record = wf.m.create_workflow(_doc('pinned', [first]))
    wf.m.start_run(record['id'])
    call = wf.dispatch.calls[-1]
    assert call.get('model_override') == 'claude-sonnet-5'
    assert call.get('effort_override') == 'low'


def test_unpinned_agent_step_sends_no_model(wf):
    record = wf.m.create_workflow(_doc('plain', [_agent('first')]))
    wf.m.start_run(record['id'])
    assert not wf.dispatch.calls[-1].get('model_override')
    assert wf.dispatch.calls[-1].get('effort_override') is None


def test_malformed_step_model_is_refused_at_save(wf):
    bad = _agent('first')
    bad['model'] = '--dangerously-skip-permissions'
    assert any('invalid model' in e for e in wf.m.validate_workflow(_doc('bad', [bad])))


def test_unhonourable_pin_fails_the_step_loudly(wf, monkeypatch):
    """Dispatch refuses an incoherent pin (ValueError); the run must FAIL
    visibly, never fall back to a default model."""
    def refuse(project_id, task, **kw):
        raise ValueError("model 'gemini-3-pro' belongs to provider 'gemini', not 'claude'")
    monkeypatch.setattr(wf.m, '_dispatch_agent_internal', refuse)
    node = _agent('first')
    node['model'] = 'gemini-3-pro'
    record = wf.m.create_workflow(_doc('mismatch', [node]))
    run = wf.m.start_run(record['id'])
    assert run['status'] == 'failed'
    assert 'gemini-3-pro' in (run.get('error') or '')


# ── MC-962: agent-assisted draft + review ────────────────────────────────────
#
# `_run_toolless` is the one seam that leaves this module for a model call
# (`mc.agent_runtime.run_text_transform`, the same toolless primitive
# `mc/mail_launder.py` uses) -- monkeypatching it here keeps every test
# hermetic, the same discipline `_dispatch_agent_internal`/`_DispatchRecorder`
# already give the runner tests above. `default_runtime_name()` itself is
# NOT mocked: it only reads `state.CONFIG` and never spawns anything, so
# calling the real one (falls back to 'claude') is fine.

_VALID_DRAFT_JSON = json.dumps({
    'format': 2, 'name': 'Triage new items', 'description': 'one sentence',
    'trigger': {'type': 'manual'}, 'enabled': True,  # model saying enabled -- must be ignored
    'nodes': [{'name': 'triage', 'type': 'agent', 'project_id': 'p1',
              'prompt': 'look at things', 'x': 0, 'y': 0}],
    'edges': [],
})

_MISSING_PROMPT_DRAFT_JSON = json.dumps({
    'format': 2, 'name': 'Triage new items', 'description': '',
    'trigger': {'type': 'manual'},
    'nodes': [{'name': 'triage', 'type': 'agent', 'project_id': 'p1',
              'prompt': '', 'x': 0, 'y': 0}],
    'edges': [],
})

_DISALLOWED_VERB_DRAFT_JSON = json.dumps({
    'format': 2, 'name': 'bad', 'description': '',
    'trigger': {'type': 'manual'},
    'nodes': [{'name': 'shell', 'type': 'action', 'action': 'shell_exec',
              'config': {'cmd': 'rm -rf /'}}],
    'edges': [],
})


class _ToollessRecorder:
    """Stand-in for `mc.workflows._run_toolless`: returns queued responses in
    order (repeating the last one once exhausted), records every call."""
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, provider, prompt, *, timeout):
        self.calls.append({'provider': provider, 'prompt': prompt, 'timeout': timeout})
        idx = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[idx]


def _raising_toolless(*exc_args):
    def _fn(provider, prompt, *, timeout):
        raise RuntimeError('engine unavailable')
    return _fn


def test_draft_workflow_valid_on_first_attempt(wf, monkeypatch):
    rec = _ToollessRecorder(_VALID_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.draft_workflow('triage new backlog items', 'p1')
    assert result['ok'] is True
    assert result['valid'] is True
    assert result['errors'] == []
    assert len(rec.calls) == 1
    definition = result['definition']
    assert definition['format'] == 2
    assert definition['enabled'] is False  # forced, even though the model said True
    assert definition['nodes'][0]['project_id'] == 'p1'
    # never persisted -- draft_workflow never touches the store
    assert wf.m.list_workflows() == []


def test_draft_workflow_repairs_after_validator_error(wf, monkeypatch):
    rec = _ToollessRecorder(_MISSING_PROMPT_DRAFT_JSON, _VALID_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.draft_workflow('triage new backlog items', 'p1')
    assert len(rec.calls) == 2
    assert 'missing prompt' in rec.calls[1]['prompt']  # validator errors fed back verbatim
    assert result['ok'] is True
    assert result['valid'] is True
    assert result['errors'] == []


_BRANCH_DRAFT_JSON = json.dumps({
    'format': 2, 'name': 'Backlog triage with branch', 'description': 'Triage then branch.',
    'trigger': {'type': 'manual'}, 'enabled': True,
    # The model is never trusted for position -- these three all share the
    # same explicit (0, 0) the way an under-specified model completion
    # regularly does -- and it names no `trigger.entry` at all (nothing in
    # `_NODE_VOCAB_DOC` tells it to). MC-962 follow-up (Dave, Ron's second
    # screenshot): unfixed, a draft shaped exactly like this rendered all
    # three cards stacked and left the trigger unwired to "triage".
    'nodes': [
        {'name': 'triage', 'type': 'agent', 'project_id': 'p1', 'prompt': 'look for new items', 'x': 0, 'y': 0},
        {'name': 'items_found', 'type': 'action', 'action': 'backlog_add', 'config': {}, 'x': 0, 'y': 0},
        {'name': 'no_new_items', 'type': 'wait', 'config': {}, 'x': 0, 'y': 0},
    ],
    'edges': [
        {'from': 'triage', 'to': 'items_found', 'when': 'items_found'},
        {'from': 'triage', 'to': 'no_new_items', 'when': 'otherwise'},
    ],
})


def test_draft_workflow_branch_lays_out_without_overlap_and_wires_trigger(wf, monkeypatch):
    """MC-962 follow-up (Dave, Ron's screenshot 2): a multi-step branch draft
    must not (a) stack two nodes on the same box, or (b) leave the trigger
    with no edge into the entry step. Bounding boxes use the same card W/H
    the client renders (WFB_TOOL_SPOT_CARD_W/H in workflow-builder.js) so
    this catches real visual overlap, not just identical (x, y) pairs."""
    CARD_W, CARD_H = 260, 140
    rec = _ToollessRecorder(_BRANCH_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.draft_workflow('triage new items and branch on whether any were found', 'p1')
    assert result['ok'] is True
    definition = result['definition']
    nodes = definition['nodes']
    assert len(nodes) == 3

    def _box(n):
        return (n['x'], n['y'], n['x'] + CARD_W, n['y'] + CARD_H)

    def _overlaps(a, b):
        return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]

    boxes = [_box(n) for n in nodes]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            assert not _overlaps(boxes[i], boxes[j]), \
                f"{nodes[i]['name']} overlaps {nodes[j]['name']}: {boxes[i]} vs {boxes[j]}"

    # The trigger must be wired to the entry step -- not left an unwired root.
    assert definition['trigger']['entry'] == ['triage']


def test_draft_workflow_unparseable_output_returns_ok_false(wf, monkeypatch):
    rec = _ToollessRecorder('Sure, here is a workflow for you: no JSON at all here.')
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.draft_workflow('triage new backlog items', 'p1')
    assert len(rec.calls) == 2  # retried once, still garbage
    assert result['ok'] is False
    assert result['error'] == 'draft_parse_failed'
    assert wf.m.list_workflows() == []


def test_draft_workflow_disallowed_verb_rejected_after_retry(wf, monkeypatch):
    """A verb outside ACTION_ALLOWLIST is not a shape error -- it parses fine
    -- so `validate_workflow` is what refuses it, both attempts, and the
    caller gets the draft back WITH its remaining errors rather than a bare
    ok:False (there IS a parseable draft, it's just invalid)."""
    rec = _ToollessRecorder(_DISALLOWED_VERB_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.draft_workflow('run a shell command', 'p1')
    assert len(rec.calls) == 2
    assert result['ok'] is True
    assert result['valid'] is False
    assert any('shell_exec' in e or 'action must be one of' in e for e in result['errors'])
    assert result['definition']['enabled'] is False


def test_draft_workflow_engine_call_failure_returns_ok_false(wf, monkeypatch):
    monkeypatch.setattr(wf.m, '_run_toolless', _raising_toolless())
    result = wf.m.draft_workflow('triage new backlog items', 'p1')
    assert result['ok'] is False
    assert result['error'] == 'draft_call_failed'


def test_draft_workflow_requires_description(wf):
    with pytest.raises(ValueError):
        wf.m.draft_workflow('   ', 'p1')


def test_draft_route_refused_without_origin_header(wf, monkeypatch):
    rec = _ToollessRecorder(_VALID_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    resp = wf.client.post('/api/workflows/draft',
                          json={'description': 'triage new items', 'project_id': 'p1'})
    assert resp.status_code == 403
    assert rec.calls == []  # never even called the model


def test_draft_route_succeeds_with_origin_header_and_is_not_persisted(wf, monkeypatch):
    rec = _ToollessRecorder(_VALID_DRAFT_JSON)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    resp = wf.client.post('/api/workflows/draft', headers=UI_HEADERS,
                          json={'description': 'triage new items', 'project_id': 'p1'})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['ok'] is True
    assert body['definition']['enabled'] is False
    assert wf.m.list_workflows() == []  # the route never calls create_workflow


def test_draft_route_missing_description_is_400(wf):
    resp = wf.client.post('/api/workflows/draft', headers=UI_HEADERS,
                          json={'project_id': 'p1'})
    assert resp.status_code == 400


def test_review_workflow_combines_deterministic_and_model_findings(wf, monkeypatch):
    doc = _doc('half-broken', [_agent('triage', prompt='')])  # missing prompt -> deterministic error
    findings_json = json.dumps([
        {'node': 'triage', 'severity': 'warning',
        'message': 'prompt is vague', 'suggestion': 'say what "things" means'},
        {'node': 'ghost-node-not-in-doc', 'severity': 'error', 'message': 'should be dropped'},
    ])
    rec = _ToollessRecorder(findings_json)
    monkeypatch.setattr(wf.m, '_run_toolless', rec)
    result = wf.m.review_workflow(doc=doc)
    assert result['ok'] is True
    assert result['valid'] is False
    assert any(f['message'] for f in result['findings'] if 'missing prompt' in f['message'])
    model_findings = [f for f in result['findings'] if f['severity'] == 'warning']
    assert model_findings and model_findings[0]['node'] == 'triage'
    # a node name the model invented (not in the doc) is dropped to null, not trusted verbatim
    dropped = [f for f in result['findings'] if f['message'] == 'should be dropped']
    assert dropped and dropped[0]['node'] is None


def test_review_workflow_model_failure_still_returns_deterministic_errors(wf, monkeypatch):
    doc = _doc('half-broken', [_agent('triage', prompt='')])
    monkeypatch.setattr(wf.m, '_run_toolless', _raising_toolless())
    result = wf.m.review_workflow(doc=doc)
    assert result['ok'] is True
    assert result['valid'] is False
    assert result['model_error']
    assert any('missing prompt' in f['message'] for f in result['findings'])


def test_review_workflow_by_id(wf, monkeypatch):
    record = wf.m.create_workflow(_doc('saved', [_agent('only')]))
    monkeypatch.setattr(wf.m, '_run_toolless', _ToollessRecorder('[]'))
    result = wf.m.review_workflow(workflow_id=record['id'])
    assert result['ok'] is True
    assert result['valid'] is True


def test_review_workflow_unknown_id_raises(wf):
    with pytest.raises(KeyError):
        wf.m.review_workflow(workflow_id='wf-nope')


def test_review_route_open_without_origin_header(wf, monkeypatch):
    """Read-only -- not gated like draft/CRUD/decision."""
    monkeypatch.setattr(wf.m, '_run_toolless', _ToollessRecorder('[]'))
    doc = _doc('ok', [_agent('only')])
    resp = wf.client.post('/api/workflows/review', json={'definition': doc})  # no Origin
    assert resp.status_code == 200
    assert resp.get_json()['valid'] is True


# ── MC-1188 / DCW-W3: rendered ids are checked before they become a path or URL ──

_BAD_IDS = ['*', 'MC-[0-9]', '../victim', '../../planted', 'a/b', '..', 'x..y',
            'a?b', 'a#b', 'a b', '-lead', '', 'x' * 65]


@pytest.mark.parametrize('bad', [b for b in _BAD_IDS if b])
def test_journal_append_refuses_a_bad_item_id_and_writes_nothing(wf, tmp_path, monkeypatch, bad):
    root = tmp_path / 'root'
    journal_dir = root / 'docs' / '_journal'
    journal_dir.mkdir(parents=True)
    victim = journal_dir / 'MC-9-other-item.md'
    victim.write_text('ORIGINAL', encoding='utf-8')
    outside = root / 'docs' / 'victim-notes.md'
    outside.write_text('ORIGINAL', encoding='utf-8')
    monkeypatch.setattr(wf.m, '_JOURNAL_DIR', journal_dir)
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*') if p.is_file())

    record = wf.m.create_workflow(_doc('j', [
        _action('log', 'journal_append', config={'item_id': bad, 'title': 't', 'text': 'PLANTED'})]))
    run = wf.m.get_run(wf.m.start_run(record['id'])['id'])

    assert run['steps']['log']['status'] == 'failed'
    assert victim.read_text(encoding='utf-8') == 'ORIGINAL'
    assert outside.read_text(encoding='utf-8') == 'ORIGINAL'
    after = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*') if p.is_file()
                   if not p.relative_to(tmp_path).parts[0] == 'workflow_runs'
                   and p.name != 'workflows.json')
    before = [b for b in before if not b.startswith('workflow_runs') and not b.endswith('workflows.json')]
    assert after == before


def test_journal_append_refuses_a_bad_id_that_arrived_through_a_slot(wf, tmp_path, monkeypatch):
    """The real shape of the hole: the id is an earlier agent step's reply."""
    journal_dir = tmp_path / 'docs' / '_journal'
    journal_dir.mkdir(parents=True)
    victim = tmp_path / 'docs' / 'victim-notes.md'
    victim.write_text('ORIGINAL', encoding='utf-8')
    monkeypatch.setattr(wf.m, '_JOURNAL_DIR', journal_dir)
    record = wf.m.create_workflow(_doc('slot', [
        _agent('first'),
        _action('log', 'journal_append',
                config={'item_id': '{{steps.first.output}}', 'text': 'PLANTED'})],
        edges=[_edge('first', 'log')]))
    run = wf.m.start_run(record['id'])
    _complete(wf, run, 'first', summary='../victim')
    after = wf.m.get_run(run['id'])
    assert after['steps']['log']['status'] == 'failed'
    assert victim.read_text(encoding='utf-8') == 'ORIGINAL'


def test_journal_append_still_appends_for_a_clean_id(wf, tmp_path, monkeypatch):
    journal_dir = tmp_path / '_journal'
    monkeypatch.setattr(wf.m, '_JOURNAL_DIR', journal_dir)
    record = wf.m.create_workflow(_doc('ok', [
        _action('log', 'journal_append', config={'item_id': 'a1b2c3d4', 'title': 'x', 'text': 'fine'})]))
    run = wf.m.get_run(wf.m.start_run(record['id'])['id'])
    assert run['steps']['log']['status'] == 'completed'
    assert 'fine' in next(journal_dir.glob('a1b2c3d4-*.md')).read_text(encoding='utf-8')


@pytest.mark.parametrize('bad', ['a?b', 'a#b', '../x', 'a/b', '*', ''])
@pytest.mark.parametrize('action,config', [
    ('backlog_create', {'text': 'hi'}),
    ('backlog_patch', {'item_id': 'abc12345', 'status': 'done'}),
    ('restore_point_create', {'label': 'l'}),
])
def test_http_actions_refuse_a_bad_project_id_and_make_no_request(wf, monkeypatch, action, config, bad):
    calls = []
    monkeypatch.setattr(wf.m, '_http_json', lambda *a, **k: calls.append(a) or {})
    record = wf.m.create_workflow(_doc('h', [_action('go', action, config={'project_id': 'p1', **config})]))
    # swap the (valid) saved project_id for the bad one in the stored definition
    stored = json.loads(wf.m.WORKFLOWS_PATH.read_text(encoding='utf-8'))
    stored[0]['nodes'][0]['config']['project_id'] = bad
    wf.m.WORKFLOWS_PATH.write_text(json.dumps(stored), encoding='utf-8')
    run = wf.m.get_run(wf.m.start_run(record['id'])['id'])
    assert run['steps']['go']['status'] == 'failed'
    assert calls == []


@pytest.mark.parametrize('bad', ['a?b', 'a#b', '../x', 'a/b', '*', ''])
def test_backlog_patch_refuses_a_bad_item_id_and_makes_no_request(wf, monkeypatch, bad):
    calls = []
    monkeypatch.setattr(wf.m, '_http_json', lambda *a, **k: calls.append(a) or {})
    record = wf.m.create_workflow(_doc('h', [
        _action('go', 'backlog_patch', config={'project_id': 'p1', 'item_id': 'abc12345', 'status': 'done'})]))
    stored = json.loads(wf.m.WORKFLOWS_PATH.read_text(encoding='utf-8'))
    stored[0]['nodes'][0]['config']['item_id'] = bad
    wf.m.WORKFLOWS_PATH.write_text(json.dumps(stored), encoding='utf-8')
    run = wf.m.get_run(wf.m.start_run(record['id'])['id'])
    assert run['steps']['go']['status'] == 'failed'
    assert calls == []


def test_http_actions_still_call_with_a_clean_id(wf, monkeypatch):
    calls = []
    monkeypatch.setattr(wf.m, '_http_json', lambda *a, **k: calls.append(a) or {'item': {'key': 'MC-7'}})
    record = wf.m.create_workflow(_doc('h', [
        _action('go', 'backlog_patch',
                config={'project_id': 'mission_control', 'item_id': 'abc12345', 'status': 'done'})]))
    run = wf.m.get_run(wf.m.start_run(record['id'])['id'])
    assert run['steps']['go']['status'] == 'completed'
    assert calls[0][:2] == ('PATCH', '/api/project/mission_control/backlog/abc12345')
