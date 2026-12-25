"""ML22 (MC-1179 pass 03, Distiller half): a session that ends while another
session of the same project is being distilled is queued and drained by the
running worker, not counted `skipped_reentrant` and dropped.
"""
from __future__ import annotations

import threading

import pytest

import mc.distiller as d
from mc.distill_pending import PendingSessions


@pytest.fixture
def harness(monkeypatch):
    """`_distill_extract_and_aggregate` with the inner worker and the counter
    replaced, and the module's guard state emptied."""
    counters: dict[str, int] = {}
    monkeypatch.setattr(
        d, '_increment_counter',
        lambda pid, key, n=1: counters.__setitem__(key, counters.get(key, 0) + n))
    monkeypatch.setattr(d, '_log', None)
    d._distilling_projects.discard('p1')
    d._pending_sessions.clear()
    yield counters
    d._distilling_projects.discard('p1')
    d._pending_sessions.clear()


def test_two_overlapping_session_ends_are_both_distilled(harness, monkeypatch):
    first_running = threading.Event()
    release_first = threading.Event()
    ran: list[tuple] = []

    def inner(project_id, sid, jsonl_path, unattended=False, **_flags):
        ran.append((project_id, sid, jsonl_path, unattended))
        if sid == 'sid-A':
            first_running.set()
            assert release_first.wait(10)

    monkeypatch.setattr(d, '_distill_extract_and_aggregate_inner', inner)

    worker = threading.Thread(
        target=d._distill_extract_and_aggregate,
        args=('p1', 'sid-A', 'a.jsonl'), kwargs={'unattended': False})
    worker.start()
    assert first_running.wait(10)

    # Session B ends while A is in hand: the call returns at once, queued.
    d._distill_extract_and_aggregate('p1', 'sid-B', 'b.jsonl', unattended=True)
    assert [r[1] for r in ran] == ['sid-A']
    assert d._pending_sessions.waiting('p1') == 1

    release_first.set()
    worker.join(10)
    assert not worker.is_alive()

    assert ran == [('p1', 'sid-A', 'a.jsonl', False),
                   ('p1', 'sid-B', 'b.jsonl', True)]
    assert harness.get('skipped_reentrant', 0) == 0
    assert harness.get('queued_reentrant') == 1
    assert 'p1' not in d._distilling_projects
    assert d._pending_sessions.waiting('p1') == 0


def test_a_failing_session_does_not_strand_the_queue(harness, monkeypatch):
    first_running = threading.Event()
    release_first = threading.Event()
    ran: list[str] = []

    def inner(project_id, sid, jsonl_path, unattended=False, **_flags):
        ran.append(sid)
        if sid == 'sid-A':
            first_running.set()
            assert release_first.wait(10)
            raise RuntimeError('boom')

    monkeypatch.setattr(d, '_distill_extract_and_aggregate_inner', inner)
    worker = threading.Thread(target=d._distill_extract_and_aggregate,
                              args=('p1', 'sid-A', None))
    worker.start()
    assert first_running.wait(10)
    d._distill_extract_and_aggregate('p1', 'sid-B', None)
    release_first.set()
    worker.join(10)

    assert ran == ['sid-A', 'sid-B']
    assert harness.get('daemon_thread_exception') == 1
    assert 'p1' not in d._distilling_projects


def test_another_project_is_not_queued_behind_this_one(harness, monkeypatch):
    ran: list[str] = []
    monkeypatch.setattr(d, '_distill_extract_and_aggregate_inner',
                        lambda pid, sid, jp, unattended=False, **_flags: ran.append(pid))
    d._distilling_projects.add('p1')          # p1 busy
    try:
        d._distill_extract_and_aggregate('p2', 'sid-X', None)
    finally:
        d._distilling_projects.discard('p2')
    assert ran == ['p2']


def test_full_queue_drops_the_oldest_and_counts_it(harness, monkeypatch):
    monkeypatch.setattr(d, '_pending_sessions', PendingSessions(limit=2))
    monkeypatch.setattr(d, '_distill_extract_and_aggregate_inner',
                        lambda *a, **k: None)
    d._distilling_projects.add('p1')          # a worker is in hand
    for sid in ('s1', 's2', 's3'):
        d._distill_extract_and_aggregate('p1', sid, None)
    assert harness.get('queued_reentrant') == 3
    assert harness.get('skipped_reentrant') == 1      # s1, really dropped
    assert d._pending_sessions.pop('p1')[0] == 's2'
    assert d._pending_sessions.pop('p1')[0] == 's3'
    assert d._pending_sessions.pop('p1') is None


def test_pending_sessions_keeps_one_entry_per_session():
    q = PendingSessions(limit=3)
    assert q.push('p', 'a', 1) is None
    assert q.push('p', 'b', 2) is None
    assert q.push('p', 'a', 9) is None        # same session: newer payload
    assert q.waiting('p') == 2
    assert q.pop('p') == ('a', 9)
    assert q.pop('p') == ('b', 2)
    assert q.pop('p') is None
    assert q.pop('other') is None
