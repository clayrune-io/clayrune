"""MC-1225: the caller check reads the process table once per walk, with psutil's answer."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import psutil
import pytest

from mc import caller_attribution as ca
from mc.parent_chain import parent_pids

windows_only = pytest.mark.skipif(sys.platform != 'win32', reason='Windows process table')


class Gone(Exception):
    pass


def fake(table, created, gone=()):
    """A psutil with a Windows process table. ``parents()`` must not be used."""
    class Process:
        def __init__(self, pid):
            if pid in gone or pid not in created:
                raise Gone(pid)
            self.pid = pid

        def create_time(self):
            return created[self.pid]

        def parents(self):
            raise AssertionError('one table read per ancestor')
    reads = []
    ps = SimpleNamespace(Process=Process, NoSuchProcess=Gone,
                         _pswindows=SimpleNamespace(ppid_map=lambda: reads.append(1) or dict(table)))
    return ps, reads


def test_chain_is_walked_from_one_table_read():
    ps, reads = fake({40: 30, 30: 20, 20: 10, 10: 0, 0: 0}, {40: 4., 30: 3., 20: 2., 10: 1., 0: 0.})
    assert parent_pids(ps, ps.Process(40)) == [30, 20, 10, 0]
    assert len(reads) == 1


def test_reused_parent_pid_ends_the_chain():
    # 20 started after its "child" 30: the real parent is gone, 20 is a stranger.
    ps, _ = fake({40: 30, 30: 20, 20: 10}, {40: 4., 30: 3., 20: 9., 10: 1.})
    assert parent_pids(ps, ps.Process(40)) == [30]


def test_dead_parent_ends_the_chain():
    ps, _ = fake({40: 30, 30: 20}, {40: 4., 30: 3.}, gone={20})
    assert parent_pids(ps, ps.Process(40)) == [30]


def test_loop_in_the_table_ends():
    ps, _ = fake({40: 30, 30: 20, 20: 30}, {40: 4., 30: 3., 20: 3.})
    assert parent_pids(ps, ps.Process(40)) == [30, 20]


def test_unreadable_process_raises_and_is_not_an_empty_chain():
    ps, _ = fake({40: 30}, {40: 4., 50: 5., 30: 3.})
    with pytest.raises(Gone):
        parent_pids(ps, ps.Process(50))
    ps, _ = fake({40: 30}, {40: 4., 30: 3.})

    def refused():
        raise PermissionError('table')
    ps._pswindows.ppid_map = refused
    with pytest.raises(PermissionError):
        parent_pids(ps, ps.Process(40))


def test_other_systems_use_psutil_walk():
    proc = SimpleNamespace(pid=7, parents=lambda: [SimpleNamespace(pid=3), SimpleNamespace(pid=1)])
    assert parent_pids(SimpleNamespace(), proc) == [3, 1]


def test_same_answer_as_psutil_for_this_process():
    me = psutil.Process(os.getpid())
    assert parent_pids(psutil, me) == [p.pid for p in me.parents()]


@windows_only
def test_caller_check_reads_the_table_once(monkeypatch):
    from psutil import _pswindows
    real, reads = _pswindows.ppid_map, []
    monkeypatch.setattr(_pswindows, 'ppid_map', lambda: reads.append(1) or real())
    monkeypatch.setattr(ca, '_owner_pid_system_wide', lambda *a: os.getpid())
    top = parent_pids(psutil, psutil.Process(os.getpid()))[0]
    reads.clear()
    att = ca.attribute_caller('127.0.0.1', 50000, 5199, {top: 'sess'}, own_pid=-1)
    assert (att.status, att.session_id, att.pid) == (ca.ATTRIBUTED, 'sess', top)
    assert len(reads) == 1
