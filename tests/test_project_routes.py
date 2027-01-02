"""Request-level tests for the project CRUD family
(mc/blueprints/project_routes.py).

Added with blueprint step 1.11 (MODERNIZATION_PLAN.md Phase 5): happy path,
auth-rejected path, malformed-input path across the 32-route family
(projects list, project create/update/delete, generate-summary, backlog +
notes, github + code-sync glue, attachments + serve-image, import, rules,
memory editor-CRUD, order + grid-layout).

Auth contract (same as 1.8/1.9): no route-private gate — protection is the
app-wide local_auth_gate (mc/blueprints/local_auth.py). Loopback is exempt;
a non-loopback peer with no passcode cookie gets 401 auth_required BEFORE
the handler runs.

Determinism: patches mc.blueprints.project_routes.* ONLY (the Phase-0
test-port rule — never server.*). `subprocess` is replaced on the module
with a recorder namespace so generate_summary never spawns a real claude.
github_sync / project_sync module objects are swapped for fakes on the
module. agent_sessions / terminal_sessions (mc.state objects shared with
the blueprint by import) are snapshot/cleared/restored in the fixture —
the 1.8 cross-test-pollution lesson. /api/processes is never touched, so
the 1.8 pid-reaper fixture is not needed here.
"""
import io
import json
import subprocess as real_subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

UI_ORIGIN = {'Origin': 'http://localhost:5199'}

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

LAN = {'REMOTE_ADDR': '192.168.1.50'}


HUMAN = {'Origin': 'http://localhost:5199'}  # a person at the dashboard; an agent's curl sends none


class FakeProc:
    def __init__(self, pid=990201):
        self.pid = pid
        self.killed = False

    def kill(self):
        self.killed = True


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Flask test client; projects blueprint deps patched on the MODULE."""
    import server  # noqa: F401  (registers the blueprint on first import)
    from mc import state as mc_state
    from mc.blueprints import local_auth as la
    from mc.blueprints import project_routes as pr

    # Deterministic human routing proof, isolated from the real LAN passcode.
    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    la._local_auth_set_passcode('project-crud-test-proof')
    monkeypatch.setattr(la, '_LOCAL_AUTH_FAILS', {})

    data_dir = tmp_path / 'projects'
    data_dir.mkdir()
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    mem_dir = tmp_path / 'memory'
    mem_dir.mkdir()
    monkeypatch.setattr(pr, 'DATA_DIR', data_dir)
    monkeypatch.setattr(pr, '_DATA_ROOT', tmp_path)
    monkeypatch.setattr(pr, 'UPLOADS_DIR', uploads)
    monkeypatch.setattr(pr, 'PROJECTS_BASE', tmp_path)
    monkeypatch.setattr(pr, 'SHARED_RULES_PATH', tmp_path / 'SHARED_RULES.md')
    monkeypatch.setattr(pr, '_get_memory_path',
                        lambda p: mem_dir / f"{p['id']}.md")
    monkeypatch.setattr(pr, '_resolve_claude', lambda: 'claude-stub')
    monkeypatch.setattr(pr, 'get_manager',
                        lambda pid: types.SimpleNamespace(lock=threading.Lock()))
    unregistered = []
    monkeypatch.setattr(pr, '_unregister_process', unregistered.append)
    killed_terms = []
    monkeypatch.setattr(pr, '_kill_terminal_session', killed_terms.append)
    monkeypatch.setitem(mc_state.CONFIG, 'auto_workspace_base',
                        str(tmp_path / 'ws'))

    # mc.state session maps are shared objects (blueprint imports them) —
    # snapshot, clear, restore IN PLACE; never rebind (split-brain).
    sess_snapshot = dict(mc_state.agent_sessions)
    term_snapshot = dict(mc_state.terminal_sessions)
    mc_state.agent_sessions.clear()
    mc_state.terminal_sessions.clear()

    # Recorder subprocess namespace — generate_summary must never spawn.
    run_calls = []
    holder = {
        'run': lambda cmd, kw: types.SimpleNamespace(
            returncode=0,
            stdout=json.dumps({'result': json.dumps(
                {'emoji': '⚙', 'summary': 'A test summary.'})}),
            stderr=''),
    }

    def _run(cmd, **kw):
        run_calls.append((cmd, kw))
        out = holder['run'](cmd, kw)
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(pr, 'subprocess', types.SimpleNamespace(
        run=_run, TimeoutExpired=real_subprocess.TimeoutExpired))

    # Fake sync modules (the blueprint imports the module objects).
    gh_calls = []

    class _FakeGh:
        validate_ok = (True, '')
        sync_result = (True, 'synced 2 items')

        def validate_repo(self, repo):
            gh_calls.append(('validate', repo))
            return self.validate_ok

        def sync_project(self, pid):
            gh_calls.append(('sync', pid))
            return self.sync_result

    fake_gh = _FakeGh()
    monkeypatch.setattr(pr, '_gh_sync', fake_gh)
    # github_setup fires the initial sync on a background thread — record it
    # instead of running it so assertions are deterministic.
    started_threads = []

    class _FakeThread:
        def __init__(self, *a, **kw):
            started_threads.append(kw.get('target'))

        def start(self):
            pass

    monkeypatch.setattr(pr, 'threading',
                        types.SimpleNamespace(Thread=_FakeThread))

    class _FakeProjSync:
        enable_result = (True, 'enabled')
        sync_result = (True, 'fetched')

        def enable(self, pid):
            return self.enable_result

        def disable(self, pid):
            return (True, 'disabled')

        def sync_now(self, pid):
            return self.sync_result

        def compute_status(self, p):
            return {'state': 'in-sync', 'project': p.get('id')}

        def dismiss_commit(self, pid, sha):
            if not sha:
                return (False, 'sha required')
            return (True, f'dismissed {sha}')

    fake_ps = _FakeProjSync()
    monkeypatch.setattr(pr, '_proj_sync', fake_ps)

    import server as srv
    srv.app.config['TESTING'] = True
    c = srv.app.test_client()
    c.pr = pr                          # type: ignore[attr-defined]
    c.state = mc_state                 # type: ignore[attr-defined]
    c.data_dir = data_dir              # type: ignore[attr-defined]
    c.uploads = uploads                # type: ignore[attr-defined]
    c.mem_dir = mem_dir                # type: ignore[attr-defined]
    c.tmp = tmp_path                   # type: ignore[attr-defined]
    c.holder = holder                  # type: ignore[attr-defined]
    c.run_calls = run_calls            # type: ignore[attr-defined]
    c.gh_calls = gh_calls              # type: ignore[attr-defined]
    c.fake_gh = fake_gh                # type: ignore[attr-defined]
    c.fake_ps = fake_ps                # type: ignore[attr-defined]
    c.unregistered = unregistered      # type: ignore[attr-defined]
    c.killed_terms = killed_terms      # type: ignore[attr-defined]
    c.started_threads = started_threads  # type: ignore[attr-defined]
    yield c

    mc_state.agent_sessions.clear()
    mc_state.agent_sessions.update(sess_snapshot)
    mc_state.terminal_sessions.clear()
    mc_state.terminal_sessions.update(term_snapshot)


def _seed(client, pid='tproj', **extra):
    rec = {'id': pid, 'name': 'Test Project', 'status': 'active',
           'backlog': [], **extra}
    (client.data_dir / f'{pid}.json').write_text(
        json.dumps(rec), encoding='utf-8')
    return rec


def _human_project_post(client, url, *, json):
    """Dashboard request with proof for routes that require it, such as GitHub setup."""
    return client.post(url, json={**json, 'passcode': 'project-crud-test-proof'},
                       headers={'Origin': 'http://localhost:5199'})


def test_provider_preferences_patch_and_reset_preserve_project_data(client, monkeypatch):
    from mc import engine_selection, provider_preferences
    monkeypatch.setattr(provider_preferences, 'BACKUP_ROOT', client.tmp / 'preference-backups')
    _seed(client, agent_model='claude-opus-5', agent_effort='high', description='Keep this')
    response = client.post('/api/project/tproj', json={
        'provider_overrides': {'codex': {'model': 'future-codex-model', 'effort': 'low'}}}, headers=HUMAN)
    assert response.status_code == 200
    stored = json.loads((client.data_dir / 'tproj.json').read_text())
    assert stored['provider_preferences_version'] == 1
    assert stored['description'] == 'Keep this'
    assert stored['agent_model'] == 'claude-opus-5'
    assert stored['provider_overrides']['claude']['model'] == 'claude-opus-5'
    response = client.post('/api/project/tproj', json={
        'provider_overrides': {'codex': {'model': None, 'effort': 'high'}}}, headers=HUMAN)
    assert response.status_code == 200
    stored = json.loads((client.data_dir / 'tproj.json').read_text())
    engine = engine_selection.resolve_engine({'provider_defaults': {'codex': {'model': 'global-model'}}},
                                             stored, provider_override='codex')
    assert (engine.model, engine.effort) == ('global-model', 'high')
    assert len(list((client.tmp / 'preference-backups').glob('*.json'))) == 1
    assert client.post('/api/project/tproj', json={'agent_model': 'old-client-write'}, headers=HUMAN).status_code == 409
    assert client.post('/api/project/tproj', json={'provider': 'unknown-provider'}, headers=HUMAN).status_code == 400
    assert client.post('/api/project/tproj', json={'provider_overrides': {
        'codex': {'model': 'claude-opus-5'}}}, headers=HUMAN).status_code == 400
    assert json.loads((client.data_dir / 'tproj.json').read_text()) == stored


# ── /api/projects ────────────────────────────────────────────────────────────

def test_projects_list_happy(client):
    _seed(client)
    r = client.get('/api/projects')
    assert r.status_code == 200
    projects = r.get_json()
    assert len(projects) == 1
    p = projects[0]
    assert p['id'] == 'tproj'
    assert 'live_agent' in p            # server-authoritative status field
    assert p['live_agent'] is None      # no live sessions seeded
    assert 'last_updated_relative' in p


def test_projects_list_ships_backlog_summary_not_items(client):
    """The list payload carries backlog COUNTS, never the items.

    Measured 2026-08-06, `backlog` was 91% of a 789 KB /api/projects response
    and the dashboard read three scalars out of it. Everything that renders
    item bodies lazy-loads them per project. This test is the guard: putting
    the array back silently re-inflates every boot and every 30 s poll.
    """
    _seed(client, backlog=[
        {'id': 'a', 'text': 'first open item', 'status': 'open',
         'notes': [{'text': 'x' * 500}]},
        {'id': 'b', 'text': 'second open item', 'status': 'open'},
        {'id': 'c', 'text': 'finished', 'status': 'done'},
    ])
    p = client.get('/api/projects').get_json()[0]
    assert 'backlog' not in p
    assert p['backlog_open_count'] == 2
    assert p['backlog_done_count'] == 1
    assert p['backlog_total_count'] == 3
    # The next-action line: FIRST open item, in stored order.
    assert p['backlog_next_text'] == 'first open item'
    # No item body — notes included — survives anywhere in the payload.
    assert 'x' * 500 not in json.dumps(p)
    assert 'second open item' not in json.dumps(p)


def test_projects_list_backlog_summary_empty_project(client):
    _seed(client)          # seeds backlog: []
    p = client.get('/api/projects').get_json()[0]
    assert (p['backlog_open_count'], p['backlog_done_count'],
            p['backlog_total_count'], p['backlog_next_text']) == (0, 0, 0, '')


def test_projects_list_excludes_sidecars(client):
    _seed(client)
    for sfx in client.pr.EXCLUDED_SIDECAR_SUFFIXES:
        (client.data_dir / f'tproj{sfx}').write_text('{}', encoding='utf-8')
    r = client.get('/api/projects')
    assert [p['id'] for p in r.get_json()] == ['tproj']


def test_projects_list_live_agent_priority(client):
    _seed(client)
    client.state.agent_sessions['s1'] = {
        'project_id': 'tproj', 'status': 'running', 'task': 'do x'}
    client.state.agent_sessions['s2'] = {
        'project_id': 'tproj', 'status': 'idle',
        'waiting_for_question': True, 'task': 'ask y'}
    r = client.get('/api/projects')
    la = r.get_json()[0]['live_agent']
    assert la['state'] == 'asking'      # asking outranks working
    assert la['reason'] == 'question'


# ── POST /api/project/<id> ───────────────────────────────────────────────────

def test_create_project_auto_workspace(client, monkeypatch):
    from mc.blueprints import project_routes as pr
    recreated = []
    monkeypatch.setattr(pr, '_runtime_lifecycle_service', types.SimpleNamespace(
        recreate_project=lambda project_id: recreated.append(project_id)))
    r = client.post('/api/project/newproj', json={'name': 'New'}, headers=HUMAN)
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'newproj.json').read_text(encoding='utf-8'))
    assert rec['name'] == 'New'
    ws = Path(rec['project_path'])
    assert ws.is_dir() and ws.name == 'newproj'
    assert recreated == ['newproj']


def test_create_project_auto_installs_fence_hook(client):
    # 2026-09-14, UNATTENDED_AGENT_PERMISSIONS_AUDIT §7: without this, every
    # NEW project starts with zero steward-fence coverage for its schedules/
    # workflow steps/dispatched agents/hivemind workers — the exact gap §4
    # closed for existing projects reopens silently on the next project Ron
    # adds. Steward itself must stay OFF; only the hook is installed.
    r = client.post('/api/project/newproj', json={'name': 'New'}, headers=HUMAN)
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'newproj.json').read_text(encoding='utf-8'))
    ws = Path(rec['project_path'])
    settings = json.loads((ws / '.claude' / 'settings.json').read_text(encoding='utf-8'))
    hook = settings['hooks']['PreToolUse'][0]
    assert 'fence.py' in hook['hooks'][0]['command']
    assert rec.get('steward_mode') != 'on'


def test_create_project_with_explicit_path_also_installs_fence(client, tmp_path):
    explicit = tmp_path / 'explicit-proj'
    explicit.mkdir()
    r = client.post('/api/project/explicitproj',
                    json={'id': 'explicitproj', 'name': 'Explicit', 'project_path': str(explicit)},
                    headers={'Origin': 'http://localhost:5199'})
    assert r.status_code == 200
    assert (explicit / '.claude' / 'settings.json').exists()


def test_existing_workspace_change_requires_dashboard_passcode(client):
    original = _seed(client, project_path=str(client.tmp / 'original'))
    body = {'project_path': str(client.tmp / 'changed')}
    assert client.post('/api/project/tproj', json=body).status_code == 403
    response = client.post('/api/project/tproj', json=body, headers=HUMAN)
    assert (response.status_code, response.json['error']) == (403, 'bad_passcode')
    record = client.data_dir / 'tproj.json'
    assert json.loads(record.read_text(encoding='utf-8')) == original
    assert _human_project_post(client, '/api/project/tproj', json=body).status_code == 200
    saved = json.loads(record.read_text(encoding='utf-8'))
    assert saved['project_path'] == body['project_path']
    assert 'passcode' not in saved


def test_update_project_log_msg_and_no_data(client):
    _seed(client)
    r = client.post('/api/project/tproj', json={'log_msg': 'did a thing'})
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['activity_log'][0]['msg'] == 'did a thing'
    r = client.post('/api/project/tproj', json={})
    assert r.status_code == 400


def test_projects_list_defaults_pinned_conversations_empty(client):
    _seed(client)                       # seeded record has no pin field
    p = client.get('/api/projects').get_json()[0]
    assert p['pinned_conversations'] == []   # load_projects() backfills it


def test_conversation_pin_sets_and_toggles_without_bumping_recency(client):
    _seed(client, last_updated='2020-01-01T00:00:00Z')
    # Explicit pin of one conversation (keyed on its claude_session_id)
    r = client.post('/api/project/tproj/conversation-pin',
                    json={'conversation_id': 'claude-abc', 'pinned': True})
    assert r.status_code == 200
    assert r.get_json()['pinned_conversations'] == ['claude-abc']
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['pinned_conversations'] == ['claude-abc']
    # LOAD-BEARING: pinning must NOT fake activity — recency is untouched.
    assert rec['last_updated'] == '2020-01-01T00:00:00Z'
    # A second conversation pins INDEPENDENTLY (chat-level, not project-level).
    r = client.post('/api/project/tproj/conversation-pin',
                    json={'conversation_id': 'claude-xyz', 'pinned': True})
    assert r.get_json()['pinned_conversations'] == ['claude-abc', 'claude-xyz']
    # No "pinned" key → toggle the first one back off; the other stays pinned.
    r = client.post('/api/project/tproj/conversation-pin',
                    json={'conversation_id': 'claude-abc'})
    body = r.get_json()
    assert body['pinned'] is False and body['pinned_conversations'] == ['claude-xyz']
    # Idempotent: re-pinning an already-pinned id doesn't duplicate it.
    client.post('/api/project/tproj/conversation-pin',
                json={'conversation_id': 'claude-xyz', 'pinned': True})
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['pinned_conversations'] == ['claude-xyz']


def test_conversation_pin_requires_id_and_project(client):
    _seed(client)
    assert client.post('/api/project/tproj/conversation-pin', json={}).status_code == 400
    assert client.post('/api/project/nope/conversation-pin',
                       json={'conversation_id': 'x'}).status_code == 404


def test_conversation_pin_resolves_live_session_id(client):
    # The client's cached claude_session_id can be stale (Mode B assigns it late),
    # so the server resolves it authoritatively from the live session map when
    # given the MC session_id — even if the client sends an empty conversation_id.
    _seed(client)
    client.state.agent_sessions['mcsid1'] = {
        'session_id': 'mcsid1', 'project_id': 'tproj',
        'claude_session_id': 'claude-live-1', 'status': 'running',
    }
    r = client.post('/api/project/tproj/conversation-pin',
                    json={'session_id': 'mcsid1', 'conversation_id': '', 'pinned': True})
    assert r.status_code == 200
    assert r.get_json()['pinned_conversations'] == ['claude-live-1']


def test_create_project_duplicate_path_409(client):
    ws = client.tmp / 'shared_ws'
    ws.mkdir()
    _seed(client, pid='first', project_path=str(ws))
    r = _human_project_post(client, '/api/project/second',
                    json={'name': 'Second', 'project_path': str(ws)})
    assert r.status_code == 409
    assert 'already used' in r.get_json()['error']


# ── project_path vs. the install directory (2026-09-14, a user's "update
#    blocked" report) — root cause was this exact field, unguarded ─────────

def _install_dir(client, monkeypatch):
    """Point pr._APP_DIR at a fresh tmp dir standing in for 'the running
    Clayrune install' and return it. The fixture never sets this, so a test
    that skips it would silently run against the REAL worktree checkout."""
    install = client.tmp / 'install'
    install.mkdir()
    monkeypatch.setattr(client.pr, '_APP_DIR', install)
    return install


def test_new_project_at_install_dir_refused(client, monkeypatch):
    install = _install_dir(client, monkeypatch)
    r = _human_project_post(client, '/api/project/newproj',
                    json={'name': 'New', 'project_path': str(install)})
    assert r.status_code == 400
    assert 'install directory' in r.get_json()['error']
    assert not (client.data_dir / 'newproj.json').exists()


def test_new_project_inside_install_dir_refused(client, monkeypatch):
    """Not just the exact dir — anywhere underneath it too."""
    install = _install_dir(client, monkeypatch)
    sub = install / 'some' / 'nested' / 'folder'
    sub.mkdir(parents=True)
    r = _human_project_post(client, '/api/project/newproj',
                    json={'name': 'New', 'project_path': str(sub)})
    assert r.status_code == 400
    assert not (client.data_dir / 'newproj.json').exists()


def test_project_outside_install_dir_unaffected(client, monkeypatch):
    """Control: an ordinary workspace elsewhere must be completely unaffected
    by this guard existing at all."""
    _install_dir(client, monkeypatch)
    ws = client.tmp / 'elsewhere'
    ws.mkdir()
    r = _human_project_post(client, '/api/project/newproj',
                    json={'name': 'New', 'project_path': str(ws)})
    assert r.status_code == 200


def test_install_dir_opt_in_config_allows_it(client, monkeypatch):
    """Explicit opt-in (allow_project_in_install_dir), off by default — this
    is how a genuine source-checkout dev install (this box included) keeps
    working."""
    install = _install_dir(client, monkeypatch)
    monkeypatch.setitem(client.state.CONFIG, 'allow_project_in_install_dir', True)
    r = _human_project_post(client, '/api/project/newproj',
                    json={'name': 'New', 'project_path': str(install)})
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'newproj.json').read_text(encoding='utf-8'))
    assert rec['project_path'] == str(install)


def test_existing_project_already_at_install_dir_is_grandfathered(client, monkeypatch):
    """An install upgraded from before this guard existed (mission_control's
    own project on this very box) must keep saving — re-sending the SAME
    project_path on an unrelated field edit is not a NEW assignment."""
    install = _install_dir(client, monkeypatch)
    _seed(client, pid='mission_control', project_path=str(install))
    r = _human_project_post(client, '/api/project/mission_control',
                    json={'name': 'Renamed', 'project_path': str(install)})
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'mission_control.json').read_text(encoding='utf-8'))
    assert rec['name'] == 'Renamed'
    assert rec['project_path'] == str(install)


def test_existing_project_path_change_to_install_dir_still_refused(client, monkeypatch):
    """Grandfathering covers the value it already had — it must not become a
    blanket exemption for that project to move ANYWHERE, including the
    install dir, afterward."""
    install = _install_dir(client, monkeypatch)
    elsewhere = client.tmp / 'elsewhere'
    elsewhere.mkdir()
    _seed(client, pid='proj', project_path=str(elsewhere))
    r = _human_project_post(client, '/api/project/proj',
                    json={'name': 'Test Project', 'project_path': str(install)})
    assert r.status_code == 400
    rec = json.loads((client.data_dir / 'proj.json').read_text(encoding='utf-8'))
    assert rec['project_path'] == str(elsewhere)  # unchanged on disk


# ── generate_summary ─────────────────────────────────────────────────────────

def _stub_transform(monkeypatch, result):
    """generate_summary runs through the provider-neutral transform seam; a
    test double there guarantees no real CLI is spawned."""
    from mc.blueprints import project_routes as pr
    calls = []

    def transform(provider, **kw):
        calls.append((provider, kw))
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(pr._agent_runtime, 'run_text_transform', transform)
    return calls


def test_generate_summary_happy(client, monkeypatch):
    _seed(client)
    calls = _stub_transform(monkeypatch, json.dumps(
        {'emoji': '⚙', 'summary': 'A test summary.'}))
    r = client.post('/api/project/tproj/generate_summary', json={})
    assert r.status_code == 200
    body = r.get_json()
    assert body['emoji'] == '⚙'
    assert body['summary'] == 'A test summary.'
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['summary'] == 'A test summary.'
    assert calls and calls[0][0] == 'claude'
    assert client.run_calls == []          # no feature-owned subprocess


def test_generate_summary_claude_missing_and_timeout(client, monkeypatch):
    from mc import agent_runtime
    _seed(client)
    _stub_transform(monkeypatch, agent_runtime.CLINotInstalledError('no claude'))
    assert client.post('/api/project/tproj/generate_summary',
                       json={}).status_code == 500
    _stub_transform(monkeypatch, TimeoutError('timeout after 30s'))
    assert client.post('/api/project/tproj/generate_summary',
                       json={}).status_code == 504


def test_generate_summary_unknown_project_404(client):
    assert client.post('/api/project/nope/generate_summary',
                       json={}).status_code == 404


# ── DELETE /api/project/<id> ─────────────────────────────────────────────────

def test_delete_project_full_cleanup(client, monkeypatch):
    att = client.uploads / 'tproj_it1_aa.png'
    att.write_bytes(b'png')
    _seed(client, backlog=[{'id': 'it1', 'text': 't', 'attachments': [
        {'id': 'aa', 'stored_name': 'tproj_it1_aa.png'}]}])
    (client.data_dir / 'tproj_agent_log.json').write_text('[]', encoding='utf-8')
    proc = FakeProc()
    client.state.agent_sessions['s1'] = {
        'project_id': 'tproj', 'status': 'running', 'proc': proc}
    client.state.terminal_sessions['t1'] = {
        'project_id': 'tproj', 'status': 'running'}
    revoked = []
    from mc.blueprints import project_routes as pr
    monkeypatch.setattr(pr, '_runtime_lifecycle_service', types.SimpleNamespace(
        revoke_project=lambda project_id: revoked.append(project_id)))

    r = client.delete('/api/project/tproj', headers=HUMAN)
    assert r.status_code == 200
    assert not (client.data_dir / 'tproj.json').exists()
    assert not (client.data_dir / 'tproj_agent_log.json').exists()
    assert not att.exists()
    assert proc.killed and client.unregistered == [proc.pid]
    assert 's1' not in client.state.agent_sessions
    assert 't1' not in client.state.terminal_sessions
    assert client.killed_terms == [{'project_id': 'tproj', 'status': 'running'}]
    assert revoked == ['tproj']


def test_delete_project_404(client, monkeypatch):
    from mc.blueprints import project_routes as pr
    revoked = []
    monkeypatch.setattr(pr, '_runtime_lifecycle_service', types.SimpleNamespace(
        revoke_project=lambda project_id: revoked.append(project_id)))
    assert client.delete('/api/project/nope', headers=HUMAN).status_code == 404
    assert revoked == []


def test_locked_chat_log_refuses_delete_before_changing_project_files(client, monkeypatch):
    att = client.uploads / 'tproj_attachment.png'
    att.write_bytes(b'attachment')
    _seed(client, backlog=[{'id': 'it1', 'attachments': [{'stored_name': att.name}]}])
    record = client.data_dir / 'tproj.json'
    log = client.data_dir / 'tproj_agent_log.json'
    log.write_text('[{"session_id":"old"}]', encoding='utf-8')
    files = {path: path.read_bytes() for path in (record, log, att)}
    before = {path.relative_to(client.tmp) for path in client.tmp.rglob('*')}
    replace, unlink = Path.replace, Path.unlink

    def locked_replace(path, target):
        if path == log:
            raise PermissionError(13, 'chat log is in use')
        return replace(path, target)

    def locked_unlink(path, *args, **kwargs):
        if path == log:
            raise PermissionError(13, 'chat log is in use')
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'replace', locked_replace)
    monkeypatch.setattr(Path, 'unlink', locked_unlink)
    try:
        response = client.delete('/api/project/tproj', headers=HUMAN)
    except PermissionError:
        # Flask testing propagates the old handler's uncaught sharing error.
        assert att.exists(), 'the refused delete removed the attachment'
        raise
    assert response.status_code == 503
    assert {path: path.read_bytes() for path in files} == files
    assert {path.relative_to(client.tmp) for path in client.tmp.rglob('*')} == before


def test_deleted_chat_reader_cannot_write_before_or_after_project_recreate(client, monkeypatch):
    from mc.blueprints import agent_routes as ar

    monkeypatch.setattr(ar, 'DATA_DIR', client.data_dir)
    monkeypatch.setattr(ar, '_compute_code_delta', lambda session: {})
    monkeypatch.setattr(ar, '_notify_spawner_unless_jobs_open', lambda *a: None)
    monkeypatch.setattr(ar, '_write_session_memory', lambda *a: False)
    _seed(client)
    log = client.data_dir / 'tproj_agent_log.json'
    ar._save_agent_log('tproj', [{'session_id': 'old', 'task': 'old task'}])
    old = {'project_id': 'tproj', 'session_id': 'old', 'provider': 'qwen',
           'proc': FakeProc(), 'status': 'running', 'task': 'old task',
           'log_lines': ['old answer']}
    client.state.agent_sessions['old'] = old

    assert client.delete('/api/project/tproj', headers=HUMAN).status_code == 200
    old['status'] = 'completed'
    ar._runtime_note_init(None, old)
    ar._log_agent_completion_body(old)
    recreated_by_reader = log.exists()
    assert client.post('/api/project/tproj', json={'name': 'Replacement'},
                       headers=HUMAN).status_code == 200
    ar._log_agent_completion_body(old)
    assert (recreated_by_reader, ar._load_agent_log('tproj')) == (False, [])
    new = {'project_id': 'tproj', 'session_id': 'new', 'provider': 'qwen',
           'status': 'completed', 'task': 'new task', 'log_lines': ['new answer']}
    ar._log_agent_completion_body(new)
    assert [row['session_id'] for row in ar._load_agent_log('tproj')] == ['new']


def test_delete_project_matches_disk_case_aliases(client):
    _seed(client, pid='Camel')
    if not (client.data_dir / 'camel.json').is_file():
        pytest.skip('temporary directory uses case-sensitive file names')
    proc = FakeProc()
    client.state.agent_sessions['agent'] = {
        'project_id': 'Camel', 'status': 'running', 'proc': proc}
    client.state.terminal_sessions['terminal'] = {
        'project_id': 'Camel', 'status': 'running'}
    _seed(client, pid='other')
    other = FakeProc()
    client.state.agent_sessions['other'] = {
        'project_id': 'other', 'status': 'running', 'proc': other}

    response = client.delete('/api/project/camel', headers=HUMAN)
    assert response.status_code == 200
    assert not (client.data_dir / 'Camel.json').exists()
    assert proc.killed and 'agent' not in client.state.agent_sessions
    assert 'terminal' not in client.state.terminal_sessions
    assert not other.killed and 'other' in client.state.agent_sessions


# ── backlog CRUD ─────────────────────────────────────────────────────────────

def test_backlog_get_post_patch_delete_roundtrip(client):
    _seed(client)
    assert client.get('/api/project/tproj/backlog').get_json() == []

    r = client.post('/api/project/tproj/backlog', json={'text': 'task A'}, headers=HUMAN)
    assert r.status_code == 200
    item = r.get_json()['item']
    assert item['status'] == 'open' and item['source'] == 'dashboard'

    r = client.patch(f"/api/project/tproj/backlog/{item['id']}",
                     json={'status': 'done'})
    assert r.status_code == 200
    assert r.get_json()['item']['done_at']

    r = client.delete(f"/api/project/tproj/backlog/{item['id']}")
    assert r.status_code == 200
    assert client.get('/api/project/tproj/backlog').get_json() == []


def test_backlog_malformed_and_404(client):
    _seed(client)
    assert client.post('/api/project/tproj/backlog',
                       json={'text': '  '}).status_code == 400
    assert client.post('/api/project/nope/backlog',
                       json={'text': 'x'}).status_code == 404
    assert client.patch('/api/project/tproj/backlog/zzz',
                        json={'text': 'x'}).status_code == 404
    assert client.delete('/api/project/tproj/backlog/zzz').status_code == 404
    assert client.get('/api/project/nope/backlog').status_code == 404


def test_update_project_refuses_corrupt_record_without_replacing_it(client):
    from mc.blueprints import project_routes as pr

    record = pr.DATA_DIR / 'tproj.json'
    record.write_text('{', encoding='utf-8')
    response = client.post('/api/project/tproj', json={'name': 'new'}, headers=HUMAN)
    assert response.status_code == 409
    assert record.read_text(encoding='utf-8') == '{'


def test_invalid_new_project_does_not_create_workspace(client):
    from mc import state

    workspace = Path(state.CONFIG['auto_workspace_base']) / 'tproj'
    response = _human_project_post(
        client, '/api/project/tproj', json={'default_character': 'invalid'})
    assert response.status_code == 400
    assert not workspace.exists()


def test_backlog_patch_rejects_non_text_and_logs_trimmed_notes(client, capsys):
    _seed(client, backlog=[{'id': 'item', 'text': 'before', 'status': 'open'}])
    endpoint = '/api/project/tproj/backlog/item'
    assert client.patch(endpoint, json={'text': 42}).status_code == 400
    notes = [{'text': str(index)} for index in range(51)]
    result = client.patch(endpoint, json={'notes': notes})
    assert result.status_code == 200
    assert result.get_json()['item']['notes'] == notes[1:]
    assert '1 oldest note(s)' in capsys.readouterr().out


def test_overlapping_backlog_adds_take_distinct_numbers(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from mc.blueprints import project_routes as pr

    _seed(client, backlog_key='CONC', backlog_seq=4)
    load_project = pr.load_project
    start = threading.Barrier(2)
    second_read = threading.Event()

    def synchronized_load(project_id):
        project = load_project(project_id)
        if project_id == 'tproj' and project and project['backlog_seq'] == 4:
            # On the old path, both reads can reach this point before saving.
            # On the locked path, the first completes after a bounded wait.
            if threading.current_thread().name.endswith('_0'):
                second_read.wait(timeout=0.5)
            else:
                second_read.set()
        return project

    def add(text):
        with client.application.test_client() as concurrent:
            start.wait(timeout=5)
            response = concurrent.post('/api/project/tproj/backlog',
                                       json={'text': text}, headers=HUMAN)
            assert response.status_code == 200
            return response.get_json()['item']

    monkeypatch.setattr(pr, 'load_project', synchronized_load)
    with ThreadPoolExecutor(max_workers=2) as pool:
        items = list(pool.map(add, ['first', 'second']))
    assert {item['num'] for item in items} == {5, 6}
    assert {item['key'] for item in items} == {'CONC-05', 'CONC-06'}
    assert load_project('tproj')['backlog_seq'] == 6


def test_backlog_note_append(client):
    _seed(client, backlog=[{'id': 'it1', 'text': 't'}])
    r = client.post('/api/project/tproj/backlog/it1/note',
                    json={'text': 'note 1', 'agent_code': 'ag1'})
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    note = rec['backlog'][0]['notes'][0]
    assert note['text'] == 'note 1' and note['agent_code'] == 'ag1'
    assert client.post('/api/project/tproj/backlog/it1/note',
                       json={'text': ''}).status_code == 400
    assert client.post('/api/project/tproj/backlog/zzz/note',
                       json={'text': 'x'}).status_code == 404


# ── github sync glue ─────────────────────────────────────────────────────────

def test_github_setup_happy_and_status(client):
    _seed(client)
    r = _human_project_post(client, '/api/project/tproj/github/setup',
                            json={'repo': 'owner/repo'})
    assert r.status_code == 200
    assert ('validate', 'owner/repo') in client.gh_calls
    assert len(client.started_threads) == 1   # initial sync queued
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['github_repo'] == 'owner/repo' and rec['github_sync_enabled']
    assert rec['activity_log'][0]['msg'].startswith('GitHub: Connected')

    s = client.get('/api/project/tproj/github/status').get_json()
    assert s == {'repo': 'owner/repo', 'enabled': True, 'last_sync': None}


def test_github_setup_malformed_and_invalid(client):
    _seed(client)
    assert _human_project_post(client, '/api/project/tproj/github/setup',
                               json={}).status_code == 400
    client.fake_gh.validate_ok = (False, 'no such repo')
    r = _human_project_post(client, '/api/project/tproj/github/setup',
                            json={'repo': 'bad/repo'})
    assert r.status_code == 400 and r.get_json()['error'] == 'no such repo'


def test_github_sync_now_rate_limited_429(client):
    _seed(client)
    client.fake_gh.sync_result = (False, 'Rate limited, retry later')
    assert client.post('/api/project/tproj/github/sync', headers=UI_ORIGIN).status_code == 429
    client.fake_gh.sync_result = (False, 'boom')
    assert client.post('/api/project/tproj/github/sync', headers=UI_ORIGIN).status_code == 400


def test_github_disconnect(client):
    _seed(client, github_repo='o/r', github_sync_enabled=True)
    r = client.post('/api/project/tproj/github/disconnect', headers=UI_ORIGIN)
    assert r.status_code == 200
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['github_repo'] == '' and not rec['github_sync_enabled']


# ── code-sync glue ───────────────────────────────────────────────────────────

def test_code_sync_lifecycle(client):
    _seed(client)
    assert _human_project_post(client, '/api/project/tproj/code-sync/enable',
                               json={}).status_code == 200
    assert client.get('/api/project/tproj/code-sync/status').get_json() == {
        'state': 'in-sync', 'project': 'tproj'}
    assert client.post('/api/project/tproj/code-sync/sync', headers=UI_ORIGIN).status_code == 200
    r = client.post('/api/project/tproj/code-sync/dismiss', json={'sha': 'abc'})
    assert r.status_code == 200 and 'abc' in r.get_json()['message']
    assert client.post('/api/project/tproj/code-sync/dismiss',
                       json={}).status_code == 400
    assert client.post('/api/project/tproj/code-sync/disable', headers=UI_ORIGIN).status_code == 200
    assert _human_project_post(client, '/api/project/nope/code-sync/enable',
                               json={}).status_code == 404


def test_code_sync_rate_limited_429(client):
    _seed(client)
    client.fake_ps.sync_result = (False, 'rate limited (60s)')
    assert client.post('/api/project/tproj/code-sync/sync', headers=UI_ORIGIN).status_code == 429


# ── attachments + serve-image ────────────────────────────────────────────────

def test_attachment_upload_serve_delete_roundtrip(client):
    _seed(client, backlog=[{'id': 'it1', 'text': 't'}])
    r = client.post('/api/project/tproj/backlog/it1/attachments',
                    data={'file': (io.BytesIO(b'hello'), 'doc.txt')},
                    content_type='multipart/form-data')
    assert r.status_code == 200
    att = r.get_json()['attachment']
    assert att['original_name'] == 'doc.txt' and att['size'] == 5
    stored = client.uploads / att['stored_name']
    assert stored.read_bytes() == b'hello'

    r = client.get(f"/api/attachments/{att['stored_name']}")
    assert r.status_code == 200 and r.data == b'hello'
    r.close()   # Windows: send_file holds the handle until the response closes
    assert client.get('/api/attachments/zzz.txt').status_code == 404

    r = client.delete(
        f"/api/project/tproj/backlog/it1/attachments/{att['id']}")
    assert r.status_code == 200
    assert not stored.exists()


def test_attachment_upload_malformed(client):
    _seed(client, backlog=[{'id': 'it1', 'text': 't'}])
    assert client.post('/api/project/tproj/backlog/it1/attachments',
                       data={}, content_type='multipart/form-data'
                       ).status_code == 400
    assert client.post('/api/project/tproj/backlog/zzz/attachments',
                       data={'file': (io.BytesIO(b'x'), 'a.txt')},
                       content_type='multipart/form-data').status_code == 404
    assert client.delete(
        '/api/project/tproj/backlog/it1/attachments/zzz').status_code == 404


def test_attachment_per_file_cap_413(client, monkeypatch):
    _seed(client, backlog=[{'id': 'it1', 'text': 't'}])
    monkeypatch.setitem(client.state.CONFIG, 'upload_max_file_bytes', 3)
    r = client.post('/api/project/tproj/backlog/it1/attachments',
                    data={'file': (io.BytesIO(b'too big'), 'big.txt')},
                    content_type='multipart/form-data')
    assert r.status_code == 413
    assert r.get_json()['limit_bytes'] == 3
    monkeypatch.setitem(client.state.CONFIG, 'upload_max_file_bytes', 0)


def test_serve_image_allowlist(client):
    _seed(client)
    img = client.uploads / 'pic.png'
    img.write_bytes(b'\x89PNG')
    assert client.get('/api/serve-image',
                      query_string={'path': str(img)}).status_code == 200
    assert client.get('/api/serve-image').status_code == 400
    # non-image extension → 415
    txt = client.uploads / 'note.txt'
    txt.write_text('x', encoding='utf-8')
    assert client.get('/api/serve-image',
                      query_string={'path': str(txt)}).status_code == 415
    # outside every allowed root → 403 (image in the pytest basetemp parent)
    outside = client.tmp.parent / 'outside_pic_1_11.png'
    outside.write_bytes(b'\x89PNG')
    try:
        assert client.get('/api/serve-image',
                          query_string={'path': str(outside)}).status_code == 403
    finally:
        outside.unlink()


# P56: nothing served from these two routes may run script on Clayrune's origin.
_SCRIPT = b'<script>fetch("/api/projects")</script>'


def _upload(client, name, data):
    _seed(client, backlog=[{'id': 'it1', 'text': 't'}])
    r = client.post('/api/project/tproj/backlog/it1/attachments',
                    data={'file': (io.BytesIO(data), name)},
                    content_type='multipart/form-data')
    assert r.status_code == 200
    return r.get_json()['attachment']['stored_name']


@pytest.mark.parametrize('name', ['note.html', 'note.HTM', 'page.xhtml',
                                  'data.xml', 'noext'])
def test_attachment_html_and_unknown_types_download(client, name):
    stored = _upload(client, name, _SCRIPT)
    r = client.get(f'/api/attachments/{stored}')
    try:
        assert r.status_code == 200
        assert r.headers['Content-Disposition'].startswith('attachment')
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert 'sandbox' in r.headers['Content-Security-Policy']
    finally:
        r.close()


def test_attachment_svg_is_sandboxed_picture(client):
    stored = _upload(client, 'logo.svg', b'<svg xmlns="http://www.w3.org/2000/svg">'
                     b'<script>fetch("/api/projects")</script></svg>')
    r = client.get(f'/api/attachments/{stored}')
    try:
        assert r.status_code == 200
        assert not r.headers.get('Content-Disposition', '').startswith('attachment')
        assert r.mimetype == 'image/svg+xml'
        csp = r.headers['Content-Security-Policy']
        assert 'sandbox' in csp and 'allow-scripts' not in csp
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
    finally:
        r.close()


@pytest.mark.parametrize('name', ['pic.png', 'pic.JPG', 'doc.pdf', 'doc.txt'])
def test_attachment_safe_types_stay_inline(client, name):
    stored = _upload(client, name, b'x')
    r = client.get(f'/api/attachments/{stored}')
    try:
        assert r.status_code == 200
        assert not r.headers.get('Content-Disposition', '').startswith('attachment')
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert 'Content-Security-Policy' not in r.headers
    finally:
        r.close()


def test_serve_image_svg_sandboxed_raster_inline(client):
    _seed(client)
    svg = client.uploads / 'evil.svg'
    svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>')
    png = client.uploads / 'pic.png'
    png.write_bytes(b'\x89PNG')
    r = client.get('/api/serve-image', query_string={'path': str(svg)})
    try:
        assert r.status_code == 200 and r.mimetype == 'image/svg+xml'
        csp = r.headers['Content-Security-Policy']
        assert 'sandbox' in csp and 'allow-scripts' not in csp
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
    finally:
        r.close()
    r = client.get('/api/serve-image', query_string={'path': str(png)})
    try:
        assert r.status_code == 200 and r.mimetype == 'image/png'
        assert not r.headers.get('Content-Disposition', '').startswith('attachment')
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert 'Content-Security-Policy' not in r.headers
    finally:
        r.close()


def test_serve_image_siblings(client):
    _seed(client)
    folder = client.uploads / 'ivnav'
    folder.mkdir()
    for name in ('c.png', 'a.png', 'b.jpg'):
        (folder / name).write_bytes(b'\x89PNG')
    (folder / 'readme.txt').write_text('not an image', encoding='utf-8')
    target = folder / 'b.jpg'

    r = client.get('/api/serve-image/siblings', query_string={'path': str(target)})
    assert r.status_code == 200
    data = r.get_json()
    names = [Path(f).name for f in data['files']]
    assert names == ['a.png', 'b.jpg', 'c.png']   # sorted, images only
    assert data['index'] == names.index('b.jpg')

    assert client.get('/api/serve-image/siblings').status_code == 400

    # outside every allowed root → 403
    outside = client.tmp.parent / 'outside_sib_1_11.png'
    outside.write_bytes(b'\x89PNG')
    try:
        assert client.get('/api/serve-image/siblings',
                          query_string={'path': str(outside)}).status_code == 403
    finally:
        outside.unlink()

    # traversal out of the uploads dir via '..' resolves outside the
    # allowlist and is refused the same way
    traversal = str(client.uploads / 'ivnav' / '..' / '..' / '..' / 'etc' / 'passwd')
    assert client.get('/api/serve-image/siblings',
                      query_string={'path': traversal}).status_code == 403


# ── import ───────────────────────────────────────────────────────────────────

def test_import_from_changelog(client):
    ws = client.tmp / 'impws'
    ws.mkdir()
    (ws / 'CHANGELOG.md').write_text(
        '## [2026-06-10] Sprint title\n'
        '### Done\n- shipped X\n'
        '### State\n- all green\n'
        '### Next\n- do Y\n- do Z\n',
        encoding='utf-8')
    _seed(client, project_path=str(ws))
    r = client.post('/api/project/tproj/import')
    assert r.status_code == 200
    imported = r.get_json()['imported']
    assert imported['activity_log'] == 1
    assert imported['backlog'] == 2
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['description'] == 'all green'
    assert rec['next_action'] == 'do Y'
    assert rec['current_task'] == '[2026-06-10] Sprint title'


def test_import_malformed(client):
    _seed(client, project_path=str(client.tmp / 'no_such_dir'))
    assert client.post('/api/project/tproj/import').status_code == 400
    assert client.post('/api/project/nope/import').status_code == 404


# ── rules ────────────────────────────────────────────────────────────────────

@pytest.fixture
def rules_passcode(client, monkeypatch):
    from mc.blueprints import local_auth

    passcode = 'rules-test-passcode'
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', client.tmp / 'auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    local_auth._local_auth_set_passcode(passcode)
    return passcode


def test_rules_get_put_roundtrip(client, rules_passcode):
    ws = client.tmp / 'rulesws'
    ws.mkdir()
    _seed(client, project_path=str(ws))
    (client.tmp / 'SHARED_RULES.md').write_text('shared!', encoding='utf-8')

    r = client.get('/api/project/tproj/rules')
    assert r.status_code == 200
    assert r.get_json() == {'agent_rules': '', 'shared_rules': 'shared!'}

    r = client.put('/api/project/tproj/rules', headers=UI_ORIGIN,
                   json={'agent_rules': '# my rules', 'passcode': rules_passcode})
    assert r.status_code == 200
    assert (ws / 'AGENT_RULES.md').read_text(encoding='utf-8') == '# my rules'
    assert client.get(
        '/api/project/tproj/rules').get_json()['agent_rules'] == '# my rules'


def test_rules_put_invalid_path_and_malformed(client, rules_passcode):
    _seed(client, project_path='')   # no path → PUT rejected
    assert client.put('/api/project/tproj/rules', headers=UI_ORIGIN,
                      json={'agent_rules': 'x', 'passcode': rules_passcode}).status_code == 400
    ws = client.tmp / 'rules2'
    ws.mkdir()
    _seed(client, pid='t2', project_path=str(ws))
    assert client.put('/api/project/t2/rules', headers=UI_ORIGIN,
                      json={'passcode': rules_passcode}).status_code == 400
    assert client.get('/api/project/nope/rules').status_code == 404


def test_shared_rules_get_put(client, rules_passcode):
    r = client.put('/api/rules/shared', headers=UI_ORIGIN,
                   json={'shared_rules': 'be kind', 'passcode': rules_passcode})
    assert r.status_code == 200
    assert client.get(
        '/api/rules/shared').get_json()['shared_rules'] == 'be kind'
    assert client.put('/api/rules/shared', headers=UI_ORIGIN,
                      json={'passcode': rules_passcode}).status_code == 400


# ── memory editor-CRUD trio ──────────────────────────────────────────────────

def test_memory_get_put_append(client, monkeypatch):
    _seed(client)
    # MC-1266: an appended line is stamped as machine-written.
    monkeypatch.setattr('mc.memory_index_guard.today', lambda: '2026-12-17')
    r = client.get('/api/project/tproj/memory')
    assert r.status_code == 200
    assert r.get_json()['content'] == ''

    assert client.put('/api/project/tproj/memory', headers=UI_ORIGIN,
                      json={'content': 'line 1'}).status_code == 200
    assert (client.mem_dir / 'tproj.md').read_text(encoding='utf-8') == 'line 1'

    assert client.post('/api/project/tproj/memory/append',
                       json={'content': 'line 2'}).status_code == 200
    appended = 'line 1\n\n- [2026-12-17 auto] line 2'
    assert (client.mem_dir / 'tproj.md').read_text(encoding='utf-8') == appended
    assert client.get(
        '/api/project/tproj/memory').get_json()['content'] == appended


def test_memory_put_refuses_over_index_cap(client, monkeypatch):
    """MC-917: a write that would exceed index_byte_budget is refused (413,
    numbers + a consolidation instruction), not silently written. The file
    on disk must stay exactly as it was before the refused write."""
    _seed(client)
    from mc import state as mc_state
    monkeypatch.setitem(mc_state.CONFIG, 'index_byte_budget', 100)
    mp = client.mem_dir / 'tproj.md'
    mp.write_text('unchanged', encoding='utf-8')

    r = client.put('/api/project/tproj/memory', headers=UI_ORIGIN,
                   json={'content': 'x' * 150})
    assert r.status_code == 413
    body = r.get_json()
    assert body['current_bytes'] == 150
    assert body['budget_bytes'] == 100
    assert body['overflow_bytes'] == 50
    assert 'consolidate' in body
    assert mp.read_text(encoding='utf-8') == 'unchanged'  # refused, not written


def test_memory_append_refuses_over_index_cap(client, monkeypatch):
    """Same gate on the append path — combined (existing + new) is what's
    checked, and a refusal must not touch the existing content either."""
    _seed(client)
    from mc import state as mc_state
    monkeypatch.setitem(mc_state.CONFIG, 'index_byte_budget', 20)
    mp = client.mem_dir / 'tproj.md'
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text('seed content', encoding='utf-8')

    r = client.post('/api/project/tproj/memory/append',
                    json={'content': 'more content that overflows'})
    assert r.status_code == 413
    body = r.get_json()
    assert body['overflow_bytes'] > 0
    assert mp.read_text(encoding='utf-8') == 'seed content'  # untouched


def test_memory_put_append_still_work_under_cap(client, monkeypatch):
    """Regression guard: normal-sized writes are unaffected by the gate."""
    _seed(client)
    from mc import state as mc_state
    monkeypatch.setitem(mc_state.CONFIG, 'index_byte_budget', 24 * 1024)
    monkeypatch.setattr('mc.memory_index_guard.today', lambda: '2026-12-17')
    assert client.put('/api/project/tproj/memory', headers=UI_ORIGIN,
                      json={'content': 'line 1'}).status_code == 200
    assert client.post('/api/project/tproj/memory/append',
                       json={'content': 'line 2'}).status_code == 200
    assert (client.mem_dir / 'tproj.md').read_text(
        encoding='utf-8') == 'line 1\n\n- [2026-12-17 auto] line 2'


def test_memory_append_goes_through_the_index_guard(client, monkeypatch):
    """MC-1266: the append route adds lines only through
    mc.memory_index_guard. A long line is shortened (whole text kept in the
    fold file), a same-day rewording is a 409, and over budget the write is
    refused while the fold gate is closed (MC-892); opened, the oldest stamped
    lines move out and hand-typed lines stay where they are."""
    _seed(client)
    from mc import state as mc_state
    from mc import memory_index_guard as guard
    monkeypatch.setattr(guard, 'today', lambda: '2026-12-17')
    monkeypatch.setitem(mc_state.CONFIG, 'index_byte_budget', 24 * 1024)
    mp = client.mem_dir / 'tproj.md'
    mp.parent.mkdir(parents=True, exist_ok=True)
    fold = guard.fold_path_for(mp)
    hand = '- [2026-01-05] Ron: typed by hand, in the dated shape.'
    mp.write_text('# Index\n\n## Notes\n' + hand, encoding='utf-8')
    url = '/api/project/tproj/memory/append'

    # Rule 1: over 200 bytes is shortened, the link kept, the whole line stored.
    long_line = ('MC-1257 conversation list payload slimmed; ' + 'detail ' * 40
                 + 'see [Payload](payload_note.md)')
    r = client.post(url, json={'content': long_line})
    assert r.status_code == 200 and r.get_json()['added'] == 1
    short = r.get_json()['shortened'][0]['line']
    assert guard.nbytes(short) <= guard.LINE_BYTE_CAP
    assert short.endswith('[Payload](payload_note.md)')
    assert short in mp.read_text(encoding='utf-8')
    assert guard.stamp(long_line) in fold.read_text(encoding='utf-8')

    # Rule 2: the same fact reworded on the same day is refused, file untouched.
    first = ('MC-1166 delegation_waiting: empty handoff_boundary rows never '
             'verify, so the banner said waiting forever (e1fec742).')
    assert client.post(url, json={'content': first}).status_code == 200
    before = mp.read_bytes()
    r = client.post(url, json={'content': (
        'MC-1166 handoff: empty handoff_boundary rows never verify, and the '
        'delegation banner said waiting forever.')})
    assert r.status_code == 409
    assert 'delegation_waiting' in r.get_json()['duplicates'][0]['existing']
    assert mp.read_bytes() == before

    # Rule 3: at the budget, the oldest stamped line moves; the hand line stays.
    old = '- [2026-03-10 auto] MC-900 an old machine line ' + 'w ' * 60
    mp.write_text(mp.read_text(encoding='utf-8') + '\n' + old.strip(),
                  encoding='utf-8')
    size = guard.nbytes(mp.read_text(encoding='utf-8'))
    monkeypatch.setitem(mc_state.CONFIG, 'index_byte_budget', size + 20)
    new_line = {'content': 'MC-1263 chat rail cache shows in 38 ms.'}
    before = mp.read_bytes()
    r = client.post(url, json=new_line)
    assert r.status_code == 413 and mp.read_bytes() == before   # MC-892: gate closed by default
    monkeypatch.setitem(mc_state.CONFIG, 'index_fold_gate', 'ungated')
    r = client.post(url, json=new_line)
    assert r.status_code == 200 and r.get_json()['folded_out'] >= 1
    text = mp.read_text(encoding='utf-8')
    assert 'MC-1263 chat rail cache' in text and hand in text
    assert old.strip() not in text
    assert old.strip() in fold.read_text(encoding='utf-8')
    assert guard.nbytes(text) <= size + 20


def test_memory_routes_refuse_nul_with_409(client):
    """MC-1085: MEMORY.md must never gain or keep NUL bytes. Content with a
    NUL, or an on-disk index that is already NUL-filled (crash casualty), is
    a 409 and the file stays byte-for-byte as it was."""
    _seed(client)
    mp = client.mem_dir / 'tproj.md'

    r = client.put('/api/project/tproj/memory', headers=UI_ORIGIN, json={'content': 'a\x00b'})
    assert r.status_code == 409
    assert 'NUL' in r.get_json()['error']
    assert not mp.exists()

    r = client.post('/api/project/tproj/memory/append',
                    json={'content': 'a\x00b'})
    assert r.status_code == 409
    assert not mp.exists()

    zeroed = b'\x00' * 2048 + b'\r\n'
    mp.write_bytes(zeroed)
    r = client.post('/api/project/tproj/memory/append',
                    json={'content': '[2026-10-11] clean entry'})
    assert r.status_code == 409
    assert '2048' in r.get_json()['detail']
    assert mp.read_bytes() == zeroed          # not appended onto the NULs
    # PUT of clean content is the restore path and must still work.
    assert client.put('/api/project/tproj/memory', headers=UI_ORIGIN,
                      json={'content': 'restored'}).status_code == 200
    assert mp.read_text(encoding='utf-8') == 'restored'


def test_memory_routes_take_the_scribe_lock_and_write_atomically(
        client, monkeypatch):
    """MC-1085: PUT/append used to truncate in place with no lock. They must
    hold the same per-project lock the scribe path uses and go through
    _atomic_write_text."""
    _seed(client)
    from mc import memory as mem
    from mc.blueprints import project_routes as pr
    events = []
    real_lock = mem._get_mem_write_lock

    class _Spy:
        def __init__(self, pid):
            self._lk = real_lock(pid)
            self._pid = pid

        def __enter__(self):
            events.append(('lock', self._pid))
            return self._lk.__enter__()

        def __exit__(self, *a):
            events.append(('unlock', self._pid))
            return self._lk.__exit__(*a)

    monkeypatch.setattr(mem, '_get_mem_write_lock', lambda pid: _Spy(pid))
    real_write = pr._atomic_write_text

    def _write(path, text, *a, **kw):
        events.append(('write', Path(path).name))
        return real_write(path, text, *a, **kw)

    monkeypatch.setattr(pr, '_atomic_write_text', _write)

    assert client.put('/api/project/tproj/memory', headers=UI_ORIGIN,
                      json={'content': 'line 1'}).status_code == 200
    assert client.post('/api/project/tproj/memory/append',
                       json={'content': 'line 2'}).status_code == 200
    assert events == [
        ('lock', 'tproj'), ('write', 'tproj.md'), ('unlock', 'tproj'),
        ('lock', 'tproj'), ('write', 'tproj.md'), ('unlock', 'tproj'),
    ]


def test_memory_malformed_and_404(client):
    _seed(client)
    assert client.put('/api/project/tproj/memory', headers=UI_ORIGIN, json={}).status_code == 400
    assert client.post('/api/project/tproj/memory/append',
                       json={'content': '  '}).status_code == 400
    assert client.get('/api/project/nope/memory').status_code == 404
    assert client.put('/api/project/nope/memory', headers=UI_ORIGIN,
                      json={'content': 'x'}).status_code == 404
    assert client.post('/api/project/nope/memory/append',
                       json={'content': 'x'}).status_code == 404


# ── order + grid layout ──────────────────────────────────────────────────────

def test_project_order_and_grid_layout(client):
    _seed(client, pid='p1')
    _seed(client, pid='p2')
    r = client.post('/api/projects/order', json={'order': ['p2', None, 'p1']})
    assert r.status_code == 200
    rec1 = json.loads((client.data_dir / 'p1.json').read_text(encoding='utf-8'))
    rec2 = json.loads((client.data_dir / 'p2.json').read_text(encoding='utf-8'))
    assert rec2['display_order'] == 0 and rec1['display_order'] == 2
    assert client.get('/api/grid-layout').get_json() == {
        'order': ['p2', None, 'p1']}


def test_project_order_malformed_and_options(client):
    assert client.post('/api/projects/order', json={}).status_code == 400
    assert client.options('/api/projects/order').status_code == 204


# ── auth gate (app-wide local_auth_gate; same contract as 1.8/1.9) ──────────

def test_lan_peer_rejected_401(client):
    _seed(client)
    r = client.get('/api/projects', environ_base=LAN)
    assert r.status_code == 401
    assert r.get_json()['error'] == 'auth_required'
    r = client.post('/api/project/tproj', json={'name': 'X'},
                    environ_base=LAN)
    assert r.status_code == 401
    # handler never ran — record unchanged
    rec = json.loads((client.data_dir / 'tproj.json').read_text(encoding='utf-8'))
    assert rec['name'] == 'Test Project'


def test_loopback_exempt_twin(client):
    _seed(client)
    r = client.get('/api/projects',
                   environ_base={'REMOTE_ADDR': '127.0.0.1'})
    assert r.status_code == 200
