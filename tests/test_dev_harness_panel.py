"""The basic panel's two read routes (DH-M6). Neither may write anything."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from flask import Flask

from mc import caller_attribution as ca
from mc import dev_harness_native_plan as plans
from mc import dev_harness_panel as panel
from mc.blueprints import agent_routes, dev_harness_routes as routes, local_auth
from mc.dev_harness_catalogue import digest, load_catalogue
from mc.dev_harness_policy import lost_protections, resolve_policy
from mc.dev_harness_store import HarnessStore
from test_dev_harness_diff import repo
from test_dev_harness_native_plan import inputs, inspect, approve
from test_dev_harness_activation_evidence import install_fixture
from test_dev_harness_integration import executable, run

BROWSER = {'Origin': 'http://localhost:5199'}
URL = '/api/project/one/dev-harness'


@pytest.fixture
def client(tmp_path, monkeypatch):
    projects = {'one': {'id': 'one', 'project_path': str(tmp_path / 'one')},
                'two': {'id': 'two', 'project_path': ''}}
    (tmp_path / 'one').mkdir()
    monkeypatch.setattr(routes, '_store', None)
    monkeypatch.setattr(routes, '_load_project', lambda _: None)
    routes.wire(data_root=tmp_path / 'data', load_project_fn=projects.get)
    monkeypatch.setattr(ca, 'attribute_caller', lambda *a: ca.Attribution(ca.UNATTRIBUTED))
    monkeypatch.setattr(local_auth, '_local_auth_is_configured', lambda: True)
    monkeypatch.setattr(local_auth, '_local_auth_try_passcode', lambda value: value == 'fixture-proof')
    monkeypatch.setattr(agent_routes, 'agent_sessions', {
        'older': {'session_id': 'older', 'project_id': 'one', 'task': 'Old chat', 'started_at': '2026-01-01'},
        'newer': {'session_id': 'newer', 'project_id': 'one', 'task': 'New chat', 'started_at': '2026-02-01'},
        'private': {'session_id': 'private', 'project_id': 'one', 'task': 'x', 'incognito': True},
        'boxed': {'session_id': 'boxed', 'project_id': 'one', 'task': 'x', '_codex_unattended_sandbox': True},
        'other': {'session_id': 'other', 'project_id': 'two', 'task': 'x'}})
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    with app.test_client() as c:
        yield c, tmp_path


def files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file() and '.git' not in p.parts}


def test_overview_of_an_unconfigured_project_writes_nothing(client):
    c, root = client
    value = c.get(URL + '/overview').get_json()
    assert value['revision'] == 0 and value['mode'] is None and value['commands'] is None
    assert value['policy']['profile'] == 'local-hobby'
    assert value['evidence_id'] is None and value['runs'] == [] and value['unreadable_runs'] == 0
    assert value['prerequisites'] == {'folder': True, 'git': False, 'passcode': True}
    assert value['guidance']['installed_digest'] is None and value['guidance']['selected']
    # Only chats that can receive a job result, newest first.
    assert [chat['session_id'] for chat in value['chats']] == ['newer', 'older']
    assert not (root / 'data').exists() and files(root) == {}


def test_project_without_a_code_folder_is_a_state_not_an_error(client):
    c, _ = client
    response = c.get('/api/project/two/dev-harness/overview')
    assert response.status_code == 200
    value = response.get_json()
    assert value['prerequisites']['folder'] is False and value['guidance'] is None


def test_policy_file_in_the_project_is_only_a_starting_value(client):
    c, root = client
    path = root / 'one/.clayrune/dev-harness/policy.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'profile': 'external-product'}))
    value = c.get(URL + '/overview').get_json()
    assert value['from_repo_draft'] and value['policy']['profile'] == 'external-product'
    assert value['mode'] is None and value['draft_error'] is None
    path.write_text('{not json')
    value = c.get(URL + '/overview').get_json()
    assert value['draft_error'] and not value['from_repo_draft']
    assert value['policy']['profile'] == 'local-hobby'


def test_review_lists_exactly_what_activation_then_accepts_and_writes_nothing(client):
    c, root = client
    catalogue = load_catalogue()
    draft = {'profile': 'local-hobby'}
    body = {'draft': draft, 'mode': 'preview', 'native_plan_digest': None}
    response = c.post(URL + '/review', json=body)
    assert response.status_code == 200
    value = response.get_json()
    assert value['revision'] == 0 and value['native_losses'] == []
    assert value['protection_losses'] == lost_protections(
        None, resolve_policy(draft, catalogue), 'preview', catalogue)
    assert value['protection_losses']
    assert not (root / 'data').exists()
    activated = c.post(URL + '/activate', headers=BROWSER, json={
        'passcode': 'fixture-proof', 'expected_revision': 0, 'draft': draft, 'mode': 'preview',
        'evidence_id': None, 'acknowledged_losses': value['protection_losses'],
        'native_plan_digest': None, 'acknowledged_native_losses': value['native_losses']})
    assert activated.status_code == 200, activated.get_json()
    after = c.get(URL + '/overview').get_json()
    assert after['revision'] == 1 and after['mode'] == 'preview'


@pytest.mark.parametrize('body', [
    {'draft': {'profile': 'local-hobby'}, 'mode': 'warn', 'native_plan_digest': None},
    {'draft': {'profile': 'absent'}, 'mode': 'preview', 'native_plan_digest': None},
    {'draft': {'profile': 'local-hobby'}, 'mode': 'preview'},
    {'draft': {'profile': 'local-hobby'}, 'mode': 'preview', 'native_plan_digest': None, 'passcode': 'x'},
    {'draft': {'profile': 'local-hobby'}, 'mode': 'preview', 'native_plan_digest': '../../x'},
])
def test_review_refuses_what_it_does_not_understand(client, body):
    c, root = client
    assert c.post(URL + '/review', json=body).status_code == 400
    assert not (root / 'data').exists()


def test_unknown_project_is_not_fabricated(client):
    c, _ = client
    assert c.get('/api/project/absent/dev-harness/overview').status_code == 404
    assert c.post('/api/project/absent/dev-harness/review', json={
        'draft': {'profile': 'local-hobby'}, 'mode': 'preview', 'native_plan_digest': None}).status_code == 404


def test_overview_after_a_real_measured_run_and_then_drift(executable):
    store, project, *_ = executable
    catalogue = load_catalogue()
    install_fixture(executable)
    proposal = inspect(executable)
    approve(executable, proposal)
    result = run(executable, measurement=True)
    before = files(store.root)
    value = panel.overview(store, project, catalogue)
    assert value['mode'] == 'preview' and value['revision'] == 1 and not value['drift']
    assert value['native_plan_digest'] == proposal['native_plan_digest']
    assert [s['id'] for s in value['commands']['steps']] == ['unit']
    assert value['tools'] == [{'id': 'unit', 'recipe_id': 'pytest', 'approved': True, 'found': True}]
    assert value['evidence_id'] == result.record['measured_evidence_id']
    assert value['runs'][0]['run_id'] == result.record['run_id']
    assert value['runs'][0]['status'] == 'pass' and value['runs'][0]['kind'] == 'preview'
    assert files(store.root) == before
    (Path(project['project_path']) / 'pyproject.toml').write_text('[tool.changed]\n')
    assert panel.overview(store, project, catalogue)['drift'] is True


def test_a_run_measured_for_an_earlier_revision_is_not_offered_for_enforce(executable):
    store, project, *_ = executable
    catalogue = load_catalogue()
    install_fixture(executable)
    proposal = inspect(executable)
    approve(executable, proposal)
    run(executable, measurement=True)
    assert panel.overview(store, project, catalogue)['evidence_id']
    approve(executable, proposal, mode='off', revision=1)
    value = panel.overview(store, project, catalogue)
    assert value['revision'] == 2 and value['runs'] and value['evidence_id'] is None


def test_recent_runs_refuses_changed_and_foreign_records(tmp_path):
    store = HarnessStore(tmp_path)
    folder = store.project_dir('one') / 'integration_runs'
    folder.mkdir(parents=True)

    def record(name, age, *, project_id='one', tamper=False):
        value = {'project_id': project_id, 'run_id': name * 32, 'revision': 1, 'status': 'pass',
                 'source': {'kind': 'preview'}, 'standards_hold': False}
        value['content_digest'] = digest(value)
        if tamper:
            value['status'] = 'fail'
        path = folder / (name * 32 + '.json')
        path.write_text(json.dumps(value))
        os.utime(path, (1_700_000_000 - age, 1_700_000_000 - age))

    record('a', 30)
    record('b', 10)
    record('c', 20, tamper=True)
    record('d', 0, project_id='two')
    rows, unreadable = panel.recent_runs(store, 'one')
    assert [r['run_id'][0] for r in rows] == ['b', 'a'] and unreadable == 2
    assert [r['run_id'][0] for r in panel.recent_runs(store, 'one', limit=1)[0]] == ['b']
    assert panel.recent_runs(store, 'none-yet') == ([], 0)


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {
    'user guide': ('docs/USER_GUIDE.md', r'### Check commands.*?```json\r?\n(.*?)```'),
    'panel placeholder': ('static/js/dev-harness-view.js', r'COMMANDS_EXAMPLE = `(.*?)`;'),
}


@pytest.mark.parametrize('where', sorted(EXAMPLES))
def test_the_command_example_people_copy_is_accepted(tmp_path, where):
    path, pattern = EXAMPLES[where]
    value = json.loads(re.search(pattern, (ROOT / path).read_text(encoding='utf-8'), re.S).group(1))
    # Only the two machine-specific paths are filled in.
    value['steps'][0]['launcher'][0] = sys.executable
    value['steps'][0]['tool_roots'] = [str(Path(pytest.__file__).parent)]
    work = tmp_path / 'work'
    (work / 'tests').mkdir(parents=True)
    (work / 'tests/test_one.py').write_text('def test_one():\n    pass\n')
    for args in (['init', '-q'], ['add', '.'],
                 ['-c', 'user.name=x', '-c', 'user.email=x@example.invalid', 'commit', '-qm', 'one']):
        subprocess.run(['git', *args], cwd=work, check=True)
    result = plans.inspect_plan(
        store=HarnessStore(tmp_path / 'data'), project={'id': 'one', 'project_path': str(work)},
        draft={'profile': 'local-hobby', 'native_checks': value['native_checks']},
        catalogue=load_catalogue(), steps=value['steps'], groups=value['groups'])
    assert result['commands'][0][-2:] == ['-q', 'tests']
