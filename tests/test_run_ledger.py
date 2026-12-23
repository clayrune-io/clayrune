"""Run ledger rows (dac7c0e5): written at the start, closed once, private when
the chat is incognito. Every "vendor" here is a Python child or a fake."""
import json
import sys
import threading
from types import SimpleNamespace

import pytest

from mc import agent_runtime, run_ledger, run_ledger_chat, run_ledger_spawn_watch, run_ledger_store, state
from mc.usage_breakdown_store import UsageBreakdownStore


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    db = tmp_path / 'usage.sqlite'
    UsageBreakdownStore(db)
    monkeypatch.setattr(run_ledger, '_db_path', None)
    monkeypatch.setattr(run_ledger, '_spool_dir', tmp_path / 'spool')
    run_ledger.configure(db)
    monkeypatch.setattr(run_ledger_chat, '_open', {})
    monkeypatch.setattr(state, 'agent_sessions', {})

    def rows():
        with UsageBreakdownStore(db)._connection(write=False) as c:
            return run_ledger_store.list_runs(c)
    yield SimpleNamespace(db=db, rows=rows, tmp=tmp_path)
    run_ledger.configure(None)


def one(ledger) -> dict:
    rows = ledger.rows()
    assert len(rows) == 1, rows
    return rows[0]


# ── record ───────────────────────────────────────────────────────────────────

def test_row_is_on_disk_before_the_call_and_closed_after(ledger):
    with run_ledger.record(provider='claude', feature='x', model='m') as run:
        during = one(ledger)
        assert (during['status'], during['ended_at']) == ('running', None)
        run.done(exit_code=0, usage={'input_tokens': 5, 'cache_read_input_tokens': 7, 'output_tokens': 2})
    row = one(ledger)
    assert (row['status'], row['exit_code'], row['tokens_in'], row['tokens_out']) == ('ok', 0, 12, 2)
    assert row['ended_at'] >= row['started_at']


def test_unknown_tokens_stay_unknown_not_zero(ledger):
    with run_ledger.record(provider='claude', feature='x'):
        pass
    row = one(ledger)
    assert row['tokens_in'] is None and row['tokens_out'] is None


def test_exception_marks_failed_without_its_text(ledger):
    with pytest.raises(ValueError):
        with run_ledger.record(provider='claude', feature='x'):
            raise ValueError('my private prompt')
    row = one(ledger)
    assert (row['status'], row['error_type']) == ('failed', 'ValueError')
    assert 'private prompt' not in json.dumps(row)


def test_crash_leaves_a_row_the_next_server_closes_as_end_unknown(ledger):
    run_ledger.start(provider='codex', feature='x')
    with UsageBreakdownStore(ledger.db)._connection(write=True) as db:
        assert run_ledger_store.close_abandoned(db, alive=()) == 1
    assert (one(ledger)['status'], one(ledger)['ended_at']) == ('end_unknown', None)


def test_a_range_leaves_out_old_rows_whose_end_was_never_seen(ledger):
    old, new = '2026-01-01T00:00:00+00:00', '2026-02-01T00:00:00+00:00'
    for run_id, status, at in (('seen', 'seen', old), ('lost', 'end_unknown', old),
                               ('going', 'running', old), ('recent', 'seen', new)):
        run_ledger._write('insert', run_ledger_store.clean({
            'run_id': run_id, 'kind': 'other', 'feature': 'x', 'provider': 'codex',
            'started_at': at, 'status': status}))
    with UsageBreakdownStore(ledger.db)._connection(write=False) as db:
        rows = run_ledger_store.list_runs(db, since='2026-01-31T00:00:00+00:00')
    assert {r['run_id'] for r in rows} == {'going', 'recent'}


def test_same_vendor_nested_is_one_row_other_vendor_is_its_own(ledger):
    with run_ledger.record(provider='claude', feature='outer'):
        with run_ledger.record(provider='claude', feature='inner'):
            pass
        with run_ledger.record(provider='anthropic_api', feature='api'):
            pass
    assert sorted(r['feature'] for r in ledger.rows()) == ['api', 'outer']


def test_cause_travels_to_another_thread(ledger):
    def work():
        with run_ledger.record(provider='claude', feature='x'):
            pass
    with run_ledger.because('schedule:ab', project_id='p1'):
        t = threading.Thread(target=run_ledger.carry(work))
    t.start()
    t.join()
    assert (one(ledger)['cause'], one(ledger)['project_id']) == ('schedule:ab', 'p1')


def test_failing_ledger_never_breaks_the_call(ledger, monkeypatch):
    monkeypatch.setattr(run_ledger, 'apply', lambda *a: (_ for _ in ()).throw(OSError('disk')))
    with run_ledger.record(provider='claude', feature='x'):
        pass
    monkeypatch.undo()
    # The rows went to the spool and are read in later.
    run_ledger.configure(ledger.db)
    assert run_ledger.ingest_spool(ledger.tmp / 'spool') == 2
    assert one(ledger)['status'] == 'ok'
    run_ledger.configure(None)


# ── engines ──────────────────────────────────────────────────────────────────

class _Engine(agent_runtime.AgentRuntime):  # type: ignore[abstract]
    name = 'claude'
    result = None

    def oneshot(self, **kw):  # type: ignore[override]
        return self.result

    def stream_text(self, **kw):  # type: ignore[override]
        yield 'a'
        yield 'b'


def _engine():
    _Engine.__abstractmethods__ = frozenset()  # type: ignore[attr-defined]
    return _Engine()


def test_direct_oneshot_is_recorded_with_its_caller(ledger):
    engine = _engine()
    engine.result = SimpleNamespace(usage={'input_tokens': 3, 'output_tokens': 1})
    engine.oneshot(model='m', prompt='secret words')
    row = one(ledger)
    assert (row['provider'], row['model'], row['kind']) == ('claude', 'm', 'text')
    assert row['feature'].endswith('test_direct_oneshot_is_recorded_with_its_caller')
    assert 'secret words' not in json.dumps(row)


def test_oneshot_that_never_started_its_cli_says_so(ledger):
    _engine().oneshot()
    assert one(ledger)['status'] == 'not_started'


def test_stream_abandoned_by_its_reader_is_stopped(ledger):
    stream = _engine().stream_text()
    assert next(stream) == 'a'
    assert one(ledger)['status'] == 'running'
    stream.close()
    assert one(ledger)['status'] == 'stopped'


# ── spawn watch ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('args, expected', [
    (['codex', 'exec', '--ephemeral', 'x'], ('codex', True)),
    ([r'C:\x\claude.exe', '-p', 'hi'], ('claude', True)),
    (['codex', '--version'], ('codex', False)),
    (['codex', '--profile', 'p', 'mcp', 'list'], ('codex', False)),
    (['cmd', '/c', 'codex.cmd', 'login', 'status'], ('codex', False)),
    ('bash -c "cd x && codex exec y"', ('codex', True)),
    (['git', 'commit', '-m', 'claude'], None),
    (['grep', 'codex', 'file'], None),
])
def test_identify(args, expected):
    assert run_ledger_spawn_watch.identify(None, args) == expected


def test_unwrapped_vendor_start_leaves_a_seen_row(ledger):
    run_ledger_spawn_watch.install()
    # The event CPython raises inside subprocess.Popen. tests/conftest.py refuses
    # to start anything called codex, so the program itself is not run.
    sys.audit('subprocess.Popen', None, ['codex', 'exec', '--ephemeral', 'do not store me'], None, None)
    row = one(ledger)
    assert (row['provider'], row['status'], row['source'], row['uses_model']) == ('codex', 'seen', 'spawn_watch', 1)
    assert 'do not store me' not in json.dumps(row)


def test_checks_are_counted_per_hour_not_one_row_each(ledger):
    for _ in range(3):
        run_ledger.note_seen('codex', uses_model=False)
    assert sum(r['calls'] for r in ledger.rows()) == 3
    assert len(ledger.rows()) <= 2          # two when the hour turned in between


# ── chats ────────────────────────────────────────────────────────────────────

def _session(sid, **kw):
    return {'session_id': sid, 'project_id': 'p1', 'status': 'running', 'provider': 'claude', **kw}


def _spawn(sid, proc=None):
    proc = proc or SimpleNamespace(returncode=None, poll=lambda: None)
    return run_ledger_chat.starting(sid, 'claude', lambda: proc)


def test_chat_turn_is_private_until_its_session_is_known(ledger):
    _spawn('s1')
    assert one(ledger)['incognito'] == 1 and one(ledger)['session_id'] is None
    state.agent_sessions['s1'] = _session('s1', trigger_type='schedule', trigger_id='ab')
    run_ledger_chat.tick()
    row = one(ledger)
    assert (row['incognito'], row['session_id'], row['cause'], row['feature']) == \
        (0, 's1', 'schedule:ab', 'scheduled run')
    state.agent_sessions['s1'].update(status='idle', usage={'input_tokens': 9, 'output_tokens': 4})
    run_ledger_chat.tick()
    row = one(ledger)
    assert (row['status'], row['tokens_in'], row['tokens_out']) == ('ok', 9, 4)


def test_follow_up_without_a_new_process_gets_its_own_row(ledger):
    session = state.agent_sessions['s1'] = _session('s1', usage={'input_tokens': 9, 'output_tokens': 4})
    _spawn('s1')
    run_ledger_chat.tick()
    session['status'] = 'idle'
    run_ledger_chat.tick()
    session['status'] = 'running'
    run_ledger_chat.tick()
    session.update(status='idle', usage={'input_tokens': 19, 'output_tokens': 6})
    run_ledger_chat.tick()
    rows = ledger.rows()
    assert len(rows) == 2
    assert sorted((r['tokens_in'] or 0, r['tokens_out'] or 0) for r in rows) == [(0, 0), (10, 2)]


def test_incognito_chat_keeps_only_vendor_times_tokens(ledger):
    session = state.agent_sessions['hush'] = _session(
        'hush', incognito=True, model='claude-x', task='my secret title', trigger_type='schedule', trigger_id='zz')
    _spawn('hush')
    run_ledger_chat.tick()
    with run_ledger_chat.because_of(session):          # a side call for this chat
        with run_ledger.record(provider='claude', feature='mc.memory.x', model='claude-x', project_id='p1'):
            pass
    session.update(status='idle', usage={'input_tokens': 9, 'output_tokens': 4}, observed_model='claude-x')
    run_ledger_chat.tick()
    rows = ledger.rows()
    assert len(rows) == 2
    for row in rows:
        assert row['incognito'] == 1 and row['feature'] == 'incognito run'
        assert all(row[c] is None for c in ('project_id', 'session_id', 'cause', 'model', 'error_type'))
    assert (9, 4) in [(r['tokens_in'], r['tokens_out']) for r in rows]
    raw = ledger.db.read_bytes() + b''.join(p.read_bytes() for p in ledger.tmp.glob('usage.sqlite-wal'))
    for secret in (b'hush', b'my secret title', b'claude-x', b'schedule:zz'):
        assert secret not in raw


def test_chat_that_fails_to_start_is_recorded(ledger):
    def boom():
        raise FileNotFoundError('no cli')
    with pytest.raises(FileNotFoundError):
        run_ledger_chat.starting('s9', 'codex', boom)
    assert (one(ledger)['status'], one(ledger)['provider']) == ('failed', 'codex')
