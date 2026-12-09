"""MC-1248 store, event hooks and end-to-end disposition."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import subprocess
import sys
import threading

import pytest

from mc import agent_jobs, memory, project_ledger as ledger, project_ledger_git as ledger_git
from mc.blueprints import agent_routes, project_routes
from mc.delegation_delivery import DeliveryStore
from mc.project_ledger_view import public_ledger
from test_agent_mail_outbound import env, out, kit, setup, prepare  # noqa: F401 (shared synthetic custody fixtures)
from test_delegation_wake_not_owed import _session, _wire


@pytest.fixture
def store(tmp_path, monkeypatch):
    import server  # noqa: F401 (wire before configuring the isolated ledger)
    data = tmp_path / 'projects'
    data.mkdir(exist_ok=True)
    monkeypatch.setattr(ledger, '_project_dir', data)
    monkeypatch.setattr(memory, '_get_memory_path', lambda project: tmp_path / 'MEMORY.md')
    return ledger.Ledger(data, 'p')


def keyed(store):
    return {(f['source']['event_type'], f['source']['id']): f for f in store.snapshot()[0]}


def test_cap_is_logged_and_atomic_under_concurrent_writers(store, monkeypatch):
    monkeypatch.setattr(ledger, 'MAX_ENTRIES', 6)
    logs = []
    monkeypatch.setattr(ledger, '_log', lambda msg, **_: logs.append(msg))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n: store.write([ledger.fact('test_event', str(n), n)]), range(12)))
    rows, evicted, seeded = store.snapshot()
    assert {r['source']['id'] for r in rows} == set(map(str, range(6, 12)))
    assert evicted == 6 and not seeded
    assert len(logs) == 6 and all('cap 6, evicted 1' in line for line in logs)
    assert store.path.parent.name == 'project_ledgers'
    store.write([ledger.fact('test_event', '11', 50)], backfill=True)
    assert keyed(store)['test_event', '11']['source']['timestamp'] == ledger.fact('', '', 11)['source']['timestamp']
    store.write([ledger.fact('test_event', 'old', 55)], backfill=True)
    assert ('test_event', 'old') not in keyed(store)


def test_cap_retains_the_latest_restart_baseline(store, monkeypatch):
    monkeypatch.setattr(ledger, 'MAX_ENTRIES', 2)
    store.write([ledger.fact('server_restart_observed', 'old', 1),
                 ledger.fact('server_restart_observed', 'new', 2)])
    store.write([ledger.fact('turn_ended', str(n), n) for n in range(3, 10)])
    assert set(keyed(store)) == {('server_restart_observed', 'new'), ('turn_ended', '9')}
    assert store.snapshot()[1] == 7


def test_dispatch_and_child_completion_hooks(store, monkeypatch, tmp_path):
    routes, _ = _wire(monkeypatch, tmp_path)
    session = _session(1)
    session['status'] = 'running'
    assert routes._log_agent_dispatch_pending(session, record_usage=False)
    session['status'] = 'completed'
    routes._log_agent_completion_body(session)
    facts = keyed(store)
    assert facts['dispatch_started', 'child']['details']['parent_session_id'] == 'parent'
    assert facts['child_turn_ended', 'child:turn:1']['source']['session_id'] == 'child'
    assert not any('exact result' in repr(value) for value in facts.values())


def test_background_job_hooks_capture_exit_without_command_or_tail(store, tmp_path):
    done = threading.Event()
    job = agent_jobs.start_job(project_id='p', session_id='owner', command='private command', cwd='',
                              timeout_minutes=1, log_dir=tmp_path / 'jobs',
                              direct_argv=[sys.executable, '-c', 'raise SystemExit(7)'],
                              on_complete=lambda _: done.set())
    assert done.wait(5)
    facts = keyed(store)
    key = f"job:{job['job_id']}"
    assert facts['job_started', key]['source']['session_id'] == 'owner'
    assert facts['job_exited', key]['details'] == {'exit_code': 7, 'timed_out': False}
    assert 'private command' not in repr(facts)


def test_project_save_hook_records_committed_status_once(store, monkeypatch, tmp_path):
    monkeypatch.setattr(project_routes, 'DATA_DIR', tmp_path / 'projects')
    item = {'id': 'item', 'status': 'open', 'text': 'private backlog text'}
    project_routes.save_project('p', {'id': 'p', 'backlog': [item]})
    project_routes.record_backlog_status_change(item, 'blocked', ts='2026-12-09T17:00:00+00:00')
    item['status'] = 'blocked'
    for _ in range(2):
        project_routes.save_project('p', {'id': 'p', 'backlog': [item]})
    rows = store.snapshot()[0]
    assert len(rows) == 1 and rows[0]['details'] == {'backlog_id': 'item', 'status': 'blocked'}
    assert rows[0]['source']['session_id'] is None


def test_mail_hooks_record_accepted_send_and_verified_reply_only(out, store, tmp_path):
    prepared = prepare(out)
    intent_id = prepared['intent_id']
    archive = ledger.Ledger(tmp_path / 'projects', 'proj1')
    assert archive.snapshot()[0] == []
    assert out.outbound.send(intent_id)['state'] == 'accepted'
    value = json.loads(out.recording.calls[0][3])
    _, reply_id = out.kit.receive(value)
    facts = keyed(archive)
    assert facts['mail_intent_sent', intent_id]['source']['session_id'] == out.session['session_id']
    assert facts['mail_reply_received', reply_id]['details'] == {'intent_id': intent_id}
    assert 'Friday works' not in repr(facts)


def test_mail_subject_is_read_from_sealed_intent_without_exposing_body(out, monkeypatch):
    from mc.project_ledger_sources import mail_intents

    key = out.outbound._key()
    monkeypatch.setattr('mc.secrets_store.peek_passphrase_key', lambda: key)
    intent = prepare(out, subject='Library hours', body='PRIVATE BODY')
    assert out.outbound.send(intent['intent_id'])['state'] == 'accepted'
    projected = mail_intents(out.store.path, 'proj1', set(), include_subject=True)
    assert projected[intent['intent_id']]['subject'] == 'Library hours'
    assert 'PRIVATE BODY' not in repr(projected)
    assert not mail_intents(out.store.path, 'proj1', {out.session['session_id']}, include_subject=True)
    with out.store._tx() as db:
        assert db.execute('SELECT payload FROM mail_outbound_intents').fetchone()[0] is None
        encrypted, = db.execute('SELECT sealed_subject FROM mail_ledger_subjects').fetchone()
        assert b'Library hours' not in encrypted
        db.execute("UPDATE mail_outbound_intents SET state='expired' WHERE intent_id=?", (intent['intent_id'],))
        assert not db.execute('SELECT 1 FROM mail_ledger_subjects').fetchone()


def test_legacy_mail_ingress_hook_observes_committed_reply(store, monkeypatch, tmp_path):
    from test_agent_mail_ingress import envelope, signed
    from mc.agent_mail_ingress import MailIngress
    from mc.agent_mail_signing import ServicePin
    from mc.agent_mail_store import MailStore
    from test_agent_mail_ingress import Clock, ROUTE, TOKEN, b64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    clock = Clock()
    source = MailStore(tmp_path / 'legacy-mail.sqlite3', clock=clock)
    source.register('install1')
    source.bind_thread('install1', TOKEN, 'p', 'mail-session')
    private = Ed25519PrivateKey.generate()
    ingress = MailIngress(source)
    ingress.pin_service(ServicePin('install1', 1, 'service1', b64(private.public_key().public_bytes_raw()), ROUTE))
    ingress.bind_transport('install1', 1, 'thread1', TOKEN)
    calls = []

    def observed(path, *, reply_id):
        assert path == source.path
        assert source.get_event(reply_id)['state'] == 'local_received'
        calls.append(reply_id)

    monkeypatch.setattr('mc.agent_mail_ingress.observe_mail', observed)
    value = envelope()
    headers, raw = signed(private, value)
    assert ingress.receive(headers, raw, method='POST', path=ROUTE)['event_id'] == value['event_id']
    assert calls == [value['event_id']]


def test_continuity_extraction_records_owner_and_replaces_stale_threads(store, monkeypatch):
    project = {'id': 'p'}
    model_output = {'threads': ['investigate test fixture'], 'commitments': ['verify the copied data']}
    monkeypatch.setattr(memory, '_model_call', lambda *_: json.dumps(model_output))
    memory._extract_continuity(project, 'delta', 'fake', 'Dave', session_id='parent')
    rows = store.snapshot()[0]
    assert {r['source']['event_type'] for r in rows} == {'continuity_thread', 'continuity_promise'}
    assert all(r['source']['session_id'] == 'parent' for r in rows)
    assert 'verify the copied data' not in repr(rows)
    model_output.update(threads=[], commitments=[])
    memory._extract_continuity(project, 'delta', 'fake', 'Dave', session_id='parent')
    assert store.snapshot()[0] == []


def _git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def test_restart_and_git_release_use_observed_head_and_remote_ancestry(store, tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-b', 'main')
    _git(repo, 'config', 'user.email', 'test@example.test')
    _git(repo, 'config', 'user.name', 'Test')
    _git(repo, 'commit', '--allow-empty', '-m', 'tagged')
    _git(repo, 'tag', 'v1')
    project = {'id': 'p', 'project_path': str(repo)}
    ledger_git.observe_restart([project])
    first = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'checkout', '-b', 'clayrune/agent/child')
    _git(repo, 'commit', '--allow-empty', '-m', 'unpublished')
    tip = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', first)
    _git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    evidence = ledger_git.GitEvidence(str(repo))
    assert not evidence.landed('child', '') and evidence.released(first) == ([], 0)
    _git(repo, 'update-ref', 'refs/remotes/origin/main', tip)
    evidence = ledger_git.GitEvidence(str(repo))
    assert evidence.landed('child', '')
    rows, _ = evidence.released(first)
    assert [(r['source']['id'], loaded) for r, loaded in rows] == [(tip, False)]
    ledger_git.observe_restart([project])
    head = max(store.snapshot()[0], key=lambda r: r['source']['timestamp'])['details']['head']
    assert evidence.released(head)[0][0][1] is True
    _git(repo, 'checkout', 'main')
    _git(repo, 'branch', '-D', 'clayrune/agent/child')
    assert ledger_git.GitEvidence(str(repo)).landed('child', '', commits=tip)
    _git(repo, 'symbolic-ref', '--delete', 'refs/remotes/origin/HEAD')
    _git(repo, 'remote', 'add', 'origin', str(repo))
    _git(repo, 'branch', '--set-upstream-to=origin/main', 'main')
    assert ledger_git.GitEvidence(str(repo)).default == tip
    _git(repo, 'branch', '--unset-upstream', 'main')
    assert ledger_git.GitEvidence(str(repo)).default == first


def test_named_deleted_branch_merge_is_positive_evidence(tmp_path):
    _git(tmp_path, 'init', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 'test@example.test')
    _git(tmp_path, 'config', 'user.name', 'Test')
    _git(tmp_path, 'commit', '--allow-empty', '-m', 'base')
    _git(tmp_path, 'checkout', '-b', 'clayrune/agent/child')
    _git(tmp_path, 'commit', '--allow-empty', '-m', 'work')
    _git(tmp_path, 'checkout', 'main')
    _git(tmp_path, 'merge', '--no-ff', '--no-edit', 'clayrune/agent/child')
    _git(tmp_path, 'branch', '-D', 'clayrune/agent/child')
    evidence = ledger_git.GitEvidence(str(tmp_path))
    assert evidence.landed('child', '', started=1.)
    assert not evidence.landed('other-child', '', started=1.)


def test_backfill_and_open_first_dispositions(store, tmp_path):
    data = tmp_path / 'projects'
    project = {'id': 'p'}
    memory.write_continuity(project, owner='Dave', commitments=['show the result'])
    logs = [{'status': 'completed', 'session_id': 'history', 'ts': '2026-12-09T17:01:00+00:00',
             'spawned_by_session_id': 'parent', 'task': 'raw history should stay out'},
            {'status': 'completed', 'session_id': 'private', 'incognito': True,
             'ts': '2026-12-09T17:01:00+00:00', 'spawned_by_session_id': 'parent'}]
    archive = DeliveryStore(tmp_path / 'delegation_delivery.sqlite3', clock=lambda: 100)
    jobs = ('job:done', 'job:waiting', 'job:legacy')
    for key in (jobs[0], jobs[2], 'report:turn:1', 'handled:turn:1', 'late:turn:1'):
        payload = {'message': 'fixed delivery payload'}
        archive.enqueue(key, 'p', 'parent', payload)
        archive.accept(key, 'p', 'parent', payload)
        row = archive.claim_inbox()
        if key.startswith('handled:'):
            archive.finish_inbox(key, row['fence_token'], 'parked', state='blocked')
            assert archive.mark_handled(key, 'p')
        else:
            archive.submit_inbox(key, row['fence_token'], {'handoff_at': 110 if key.startswith('late') else 100})
    with sqlite3.connect(archive.path) as db:
        db.execute('UPDATE inbox SET submit_evidence=? WHERE event_id=?', ('legacy receipt', jobs[2]))
    store.write([ledger.fact('job_exited', key, 90, 'parent', exit_code=0) for key in jobs] + [
        ledger.fact('child_turn_ended', 'report:turn:1', 90, 'report', report_only=True),
        ledger.fact('child_turn_ended', 'handled:turn:1', 90, 'handled'),
        ledger.fact('child_turn_ended', 'late:turn:1', 90, 'late', report_only=True),
        ledger.fact('turn_ended', 'parent-turn', 110, 'parent'),
        ledger.fact('mail_intent_sent', 'mail1', 90, 'parent'),
        ledger.fact('mail_intent_sent', 'mail2', 91, 'parent'),
        ledger.fact('mail_reply_received', 'reply', 101, 'parent', intent_id='mail2'),
    ])
    view = public_ledger(data, 'p', project, agent_log=logs, live=[], mail_path=tmp_path / 'missing')
    assert view['backfilled'] and view['text_is_untrusted']
    assert [r['open'] for r in view['entries']] == sorted((r['open'] for r in view['entries']), reverse=True)
    entries = {(r['source']['event_type'], r['source']['id']): r for r in view['entries']}
    assert entries['job_exited', jobs[0]]['status'] == 'job_exit_complete'
    assert entries['job_exited', jobs[1]]['status'] == 'job_exit_pending_delivery'
    assert entries['job_exited', jobs[2]]['status'] == 'job_exit_delivered'
    assert entries['child_turn_ended', 'report:turn:1']['status'] == 'report_only_complete'
    assert entries['child_turn_ended', 'late:turn:1']['status'] == 'report_delivered'
    assert entries['child_turn_ended', 'handled:turn:1']['status'] == 'handled'
    assert entries['child_turn_ended', 'history:turn:1']['status'] == 'pending_delivery'
    assert entries['mail_intent_sent', 'mail1']['status'] == 'waiting_on_owner'
    assert entries['mail_intent_sent', 'mail2']['status'] == 'mail_answered'
    promise = next(r for r in view['entries'] if r['source']['event_type'] == 'continuity_promise')
    assert promise['details']['reported_text'] == 'show the result' and promise['source']['session_id'] is None
    assert 'raw history' not in repr(view) and 'private:turn:' not in repr(view)


def test_read_only_endpoint_uses_production_registration(store, monkeypatch, tmp_path):
    import server
    for module in (project_routes, agent_routes):
        monkeypatch.setattr(module, 'DATA_DIR', tmp_path / 'projects')
    project_routes.save_project('p', {'id': 'p'})
    client = server.app.test_client()
    assert client.get('/api/project/missing/ledger').status_code == 404
    assert client.post('/api/project/p/ledger').status_code == 405
    response = client.get('/api/project/p/ledger')
    assert response.status_code == 200
    assert response.get_json()['backfilled'] is True


def test_mail_wait_closes_on_expiry_or_human_send_and_prompt_only_reads_subject(store, monkeypatch, tmp_path):
    monkeypatch.setattr('mc.project_ledger_view.time.time', lambda: 100.)
    intents = {'expired': {'expires': 99.}, 'open': {'expires': 101., 'subject': 'Order a book'}}
    monkeypatch.setattr('mc.project_ledger_view.mail_intents', lambda *a, include_subject: {
        key: data if include_subject else {'expires': data['expires']} for key, data in intents.items()})
    store.write([ledger.fact('mail_intent_sent', key, 40, sid)
                 for key, sid in [('expired', 'one'), ('open', 'two'), ('answered', 'three')]])
    ledger.observe_user_turn('p', 'three', 20.)
    ledger.observe_user_turn('p', 'three', 45.)
    ledger.observe_user_turn('p', 'three', 30.)
    kwargs = dict(agent_log=[], live=[], mail_path=tmp_path / 'missing')
    for_prompt = public_ledger(tmp_path / 'projects', 'p', {'id': 'p'}, for_prompt=True, **kwargs)
    entries = {f['source']['id']: f for f in for_prompt['entries']}
    assert entries['expired']['status'] == 'mail_expired'
    assert entries['answered']['status'] == 'mail_answered_in_chat'
    assert entries['open']['details']['subject'] == 'Order a book'
    assert 'Order a book' not in repr(public_ledger(tmp_path / 'projects', 'p', {'id': 'p'}, **kwargs))
