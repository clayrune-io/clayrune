"""S4.4: the Distiller kill-switch gate is told the session's real flags.

`_distill_extract_and_aggregate_inner` called the gate with
`incognito: False, housekeeping: False` typed in. It relied on every caller
having filtered both. The flags now ride from the session, through the
ML22 queue, to the gate. Callers keep their own filters.
"""
import threading

import pytest

import mc.distiller as d


@pytest.fixture
def gate(monkeypatch):
    """The real gate, with a project that exists and nothing switched off.
    `reached` fills when a session got past the gate (the next step, the
    semaphore lookup, is the first thing after it)."""
    counters: dict[str, int] = {}
    reached: list[str] = []
    monkeypatch.setattr(
        d, '_increment_counter',
        lambda pid, key, n=1: counters.__setitem__(key, counters.get(key, 0) + n))
    monkeypatch.setattr(d, '_log', None)
    monkeypatch.setattr(d, '_load_project', lambda pid: {'id': pid})
    monkeypatch.setattr(d, '_cfg', lambda key, default=None: default)
    monkeypatch.setattr(d, '_pcfg', lambda project, key, default=None: default)
    from mc import off_record
    monkeypatch.setattr(off_record, 'is_off_record', lambda session: False)

    class Past(Exception):
        pass

    def semaphore(pid):
        reached.append(pid)
        raise Past()
    monkeypatch.setattr(d, '_get_per_project_semaphore', semaphore)
    d._distilling_projects.discard('p1')
    d._pending_sessions.clear()
    yield counters, reached, Past
    d._distilling_projects.discard('p1')
    d._pending_sessions.clear()


def _inner(gate, **flags):
    counters, reached, Past = gate
    try:
        d._distill_extract_and_aggregate_inner('p1', 'sid-A', None, **flags)
    except Past:
        pass
    return counters, reached


def test_a_plain_session_passes_the_gate(gate):
    counters, reached = _inner(gate)
    assert reached == ['p1']
    assert 'skipped_gated' not in counters


def test_an_incognito_session_is_gated(gate):
    counters, reached = _inner(gate, incognito=True)
    assert reached == []
    assert counters == {'skipped_gated': 1}


def test_a_housekeeping_session_is_gated(gate):
    counters, reached = _inner(gate, housekeeping=True)
    assert reached == []
    assert counters == {'skipped_gated': 1}


def test_the_gate_is_handed_the_flags_and_still_the_ids(gate, monkeypatch):
    seen = []
    monkeypatch.setattr(d, '_distiller_should_proceed',
                        lambda pid, entry, session=None: seen.append((entry, session)) or False)
    d._distill_extract_and_aggregate_inner(
        'p1', 'sid-A', 'C:/x/abc123.jsonl', incognito=True, housekeeping=False)
    assert seen == [('session_end_extract', {
        'incognito': True, 'housekeeping': False,
        'session_id': 'sid-A', 'claude_session_id': 'abc123'})]


def test_the_entry_point_carries_the_flags_to_the_gate(gate):
    counters, reached, _ = gate
    d._distill_extract_and_aggregate('p1', 'sid-A', None, incognito=True)
    d._distill_extract_and_aggregate('p1', 'sid-B', None, housekeeping=True)
    assert reached == []
    assert counters == {'skipped_gated': 2}
    assert 'p1' not in d._distilling_projects


def test_a_queued_session_keeps_its_own_flags(gate, monkeypatch):
    """Session A holds the worker; B (incognito) and C (plain) end meanwhile.
    Each is judged by its own flags when the worker reaches it."""
    counters, reached, _ = gate
    a_running, release = threading.Event(), threading.Event()
    seen: list[tuple[str, bool, bool]] = []

    def proceed(pid, entry, session=None):
        session = session or {}
        seen.append((session.get('session_id'), session.get('incognito'),
                     session.get('housekeeping')))
        if session.get('session_id') == 'sid-A':
            a_running.set()
            assert release.wait(5)
        return False
    monkeypatch.setattr(d, '_distiller_should_proceed', proceed)
    worker = threading.Thread(
        target=d._distill_extract_and_aggregate, args=('p1', 'sid-A', None))
    worker.start()
    assert a_running.wait(5)
    d._distill_extract_and_aggregate('p1', 'sid-B', None, True, incognito=True)
    d._distill_extract_and_aggregate('p1', 'sid-C', None, housekeeping=False)
    release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert seen == [('sid-A', False, False), ('sid-B', True, False), ('sid-C', False, False)]


# ── The caller: the session-end write in mc/memory.py ───────────────────────

@pytest.fixture
def session_end(tmp_path, monkeypatch):
    import server  # noqa: F401: initialize the real module's injected dependencies
    from mc import memory as mem
    monkeypatch.setattr(mem, '_get_memory_path', lambda p: tmp_path / 'MEMORY.md')
    monkeypatch.setattr(mem, '_should_condense', lambda *a, **k: False)
    monkeypatch.setattr(mem, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(mem, '_dispatch_condense', lambda *a, **k: None)
    monkeypatch.setattr(mem, '_topics_refresh_hook', None)
    monkeypatch.setattr(mem, '_scribe_extract', lambda p, session: ('Did the work.', 'extracted'))
    monkeypatch.setattr(mem, '_find_transcript_file', lambda pp, csid: None)
    monkeypatch.setattr(mem._off_record, 'is_off_record', lambda session: False)
    import beacon.hooks as beacon_hooks
    monkeypatch.setattr(beacon_hooks, 'regenerate_brief_async', lambda *a, **k: None)
    calls = []
    done = threading.Event()

    def dispatched(*args, **kwargs):
        calls.append((args, kwargs))
        done.set()
    monkeypatch.setattr(mem._distiller, '_distill_extract_and_aggregate', dispatched)

    def run(**flags):
        session = {'session_id': 'sid-A', 'claude_session_id': 'csid-A',
                   'task': 'do a thing', 'trigger_type': 'manual', **flags}
        project = {'id': 'p1', 'name': 'P1', 'project_path': 'C:/fake/project'}
        mem._write_session_memory(project, session, 'completed', '', '2026-12-24')
        assert done.wait(5)
        return calls[-1]
    return run


@pytest.mark.parametrize('flags, expected', [
    ({}, {'incognito': False, 'housekeeping': False}),
    ({'incognito': True}, {'incognito': True, 'housekeeping': False}),
    ({'housekeeping': True}, {'incognito': False, 'housekeeping': True}),
])
def test_the_session_end_write_passes_the_sessions_flags(session_end, flags, expected):
    args, kwargs = session_end(**flags)
    assert args[:2] == ('p1', 'sid-A')
    assert kwargs == expected
