"""A live agent session and the loopback caller of one request, for gate tests.

Only the OS process table is faked: `attribute_caller`, `managed_roots` and the
parent-chain walk are the real ones.
"""
from types import SimpleNamespace

from mc import caller_attribution, state, unattended
from tests.test_caller_attribution import (
    CHAIN, CURL_PID, OWN_PID, PEER_PORT, SERVER_PORT, SESSION_PID, FakePsutil, _conn,
)

_REAL_LOOKUP = caller_attribution.attribute_caller
_BROWSER_PID = 7000


def install(monkeypatch, *, trigger_type: str, from_session: bool) -> None:
    """One running session of `trigger_type`. The request comes from a shell
    under its CLI process (`from_session`), or from a process outside it."""
    pid = CURL_PID if from_session else _BROWSER_PID
    psutil = FakePsutil(conns=[_conn(PEER_PORT, SERVER_PORT, pid)],
                        parents=CHAIN if from_session else {_BROWSER_PID: [1]})
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *a: _REAL_LOOKUP(*a, own_pid=OWN_PID, psutil_mod=psutil))
    sessions = {'live': {'proc': SimpleNamespace(pid=SESSION_PID, poll=lambda: None),
                         'status': 'running', 'trigger_type': trigger_type,
                         'project_id': 'alpha', 'session_id': 'live'}}
    monkeypatch.setattr(state, 'agent_sessions', sessions)
    monkeypatch.setattr(state, 'tracked_processes', {})
    monkeypatch.setattr(unattended, 'agent_sessions', sessions)
