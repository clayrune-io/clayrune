"""Review AP31: a shim launch that missed its deadline and never wrote a
manifest must not refuse its session for ever.

`agent_uncertain_launch` keeps a marker while such a launch is unresolved, and
`spawn_engine_proc` refuses the session while the marker is there. With no
manifest nothing could ever resolve it, so one missed deadline ended the chat
until someone deleted the marker by hand. The launch is now treated as gone
once it is older than the shim's own orphan_max.

No process is started or signalled here.

Run:  .venv/Scripts/python.exe -m pytest tests/test_uncertain_launch_expiry.py -q
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from mc import agent_shim as H  # noqa: E402
from mc import agent_shim_client as C  # noqa: E402
from mc import agent_uncertain_launch as U  # noqa: E402

HOUR = 3600.0
LIMIT = float(H.DEFAULT_TIMERS['orphan_max_s'])


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(U, 'RESOLVE_WAIT_S', 0.05)
    monkeypatch.setattr(U, 'KILL_CONFIRM_S', 0.05)


def _uncertain(tmp_path, sid='s1', launch_id='L1', timers=None):
    """A launch with a spec and no manifest, failed the way the factory fails it."""
    sdir = C.session_dir(tmp_path, sid)
    sdir.mkdir(parents=True)
    spec = {'schema': H.SCHEMA, 'launch_id': launch_id, 'session_id': sid}
    if timers:
        spec['timers'] = timers
    C.write_json_atomic(sdir / 'spec.json', spec)
    with pytest.raises(RuntimeError, match='not starting a second one'):
        raise U.fail_launch(sdir, sid, launch_id, 'shim did not become ready')
    assert U.pending(sdir)['launch_id'] == launch_id
    return sdir


def _age(sdir, seconds):
    """Make the launch `seconds` old: its spec file and the marker's first sighting."""
    then = time.time() - seconds
    os.utime(sdir / 'spec.json', (then, then))
    marker = U.pending(sdir)
    marker['first_ts'] = then
    C.write_json_atomic(str(U.marker_path(sdir)), marker)


def test_a_fresh_launch_with_no_manifest_still_refuses_the_session(tmp_path):
    sdir = _uncertain(tmp_path)
    for _ in range(2):
        with pytest.raises(U.UncertainLaunchError, match='unresolved'):
            U.refuse_if_pending(sdir, 's1')
    assert U.pending(sdir) is not None


def test_the_marker_releases_itself_once_the_launch_is_older_than_orphan_max(tmp_path):
    sdir = _uncertain(tmp_path)
    _age(sdir, LIMIT - HOUR)
    with pytest.raises(U.UncertainLaunchError):
        U.refuse_if_pending(sdir, 's1')               # not old enough yet
    _age(sdir, LIMIT + 60)
    U.refuse_if_pending(sdir, 's1')                   # no error: the session may spawn again
    assert U.pending(sdir) is None, 'the marker must be gone without anyone deleting it'


def test_the_launchs_own_orphan_max_is_the_limit(tmp_path):
    sdir = _uncertain(tmp_path, timers={'orphan_max_s': 120})
    _age(sdir, 60)
    with pytest.raises(U.UncertainLaunchError):
        U.refuse_if_pending(sdir, 's1')
    _age(sdir, 200)
    U.refuse_if_pending(sdir, 's1')
    assert U.pending(sdir) is None


def test_refused_spawns_do_not_keep_the_launch_young(tmp_path):
    """Every refused spawn rewrites the marker. Its first sighting must survive
    that, or a chat that is retried often would never be released."""
    sdir = _uncertain(tmp_path)
    (sdir / 'spec.json').unlink()                     # age can only come from the marker now
    first = time.time() - (LIMIT - 30)
    marker = U.pending(sdir)
    marker['first_ts'] = first
    C.write_json_atomic(str(U.marker_path(sdir)), marker)
    with pytest.raises(U.UncertainLaunchError):
        U.refuse_if_pending(sdir, 's1')
    assert U.pending(sdir)['first_ts'] == first, 'the retry reset the age of the launch'
    assert U.pending(sdir)['ts'] > first


def test_age_is_not_borrowed_from_another_launch(tmp_path):
    sdir = _uncertain(tmp_path, launch_id='L1')
    _age(sdir, LIMIT + 60)
    # The directory was reused: spec.json now describes a later launch.
    C.write_json_atomic(sdir / 'spec.json', {'schema': H.SCHEMA, 'launch_id': 'L2'})
    old = time.time() - (LIMIT + 60)
    os.utime(sdir / 'spec.json', (old, old))
    marker = U.pending(sdir)
    marker.pop('first_ts')
    C.write_json_atomic(str(U.marker_path(sdir)), marker)
    assert U._expired(sdir, 'L1') is False, 'another launch\'s spec must not date this one'


def test_a_launch_with_a_manifest_is_never_released_by_age(tmp_path, monkeypatch):
    sdir = _uncertain(tmp_path)
    _age(sdir, LIMIT + 60)
    C.write_json_atomic(sdir / 'shim.json', {'schema': H.SCHEMA, 'launch_id': 'L1', 'shim_pid': 4242,
                                              'shim_ct': 1.0, 'cli_pid': 4243, 'cli_ct': 2.0})
    monkeypatch.setattr(C, '_teardown_started', lambda m, timeout=5.0, log=None: False)
    with pytest.raises(U.UncertainLaunchError):
        U.refuse_if_pending(sdir, 's1')               # a known shim is ended by identity, not by age
    assert U.pending(sdir) is not None


def test_the_refusal_text_says_it_clears_by_itself(tmp_path):
    sdir = _uncertain(tmp_path)
    with pytest.raises(U.UncertainLaunchError) as err:
        U.refuse_if_pending(sdir, 's1')
    assert 'clears by itself' in str(err.value)
