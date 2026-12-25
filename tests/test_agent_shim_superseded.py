"""Review AP16: an older shim that is still finishing must not write its
manifest or its exit record over a newer shim's in the same directory.

`agent_shim_client.write_spec` reuses a session's directory for a relaunch: it
drops shim.json and exit.json and writes a spec with a new launch_id. A shim
from the previous launch that outlived that (its CLI was slow to end) then
wrote its own shim.json and exit.json on the way out, so everything that reads
the directory (reconnect, adoption after a restart) saw the dead launch's pids.

Run:  .venv/Scripts/python.exe -m pytest tests/test_agent_shim_superseded.py -q
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from mc import agent_shim as shim  # noqa: E402
from mc import agent_shim_client as C  # noqa: E402

from tests.test_agent_shim import child_argv, tracker, wait_for  # noqa: E402,F401

TIMERS = {'grace_s': 999, 'exit_grace_s': 999, 'orphan_max_s': 999, 'tick_s': 0.05}


def _spec(sid, *flags):
    return C.build_spec(argv=child_argv(*flags), cwd=None, mode='oneshot', session_id=sid,
                        owner_pid=0, timers=TIMERS)


def _run(sdir):
    sh = shim.Shim(str(sdir))
    t = threading.Thread(target=sh.run, daemon=True)
    t.start()
    return sh, t


def test_an_older_shim_leaves_the_newer_shims_manifest_and_exit_record_alone(tracker, tmp_path):
    sdir = C.session_dir(tmp_path, 'ap16')
    old = _spec('ap16', '--lines', '12', '--interval', '0.1')
    C.write_spec(sdir, old)
    sh, t = _run(sdir)
    try:
        assert wait_for(lambda: (C.read_json(sdir / 'shim.json') or {}).get('launch_id') == old['launch_id'], 15)
        m = C.read_json(sdir / 'shim.json')
        tracker.add(m['cli_pid'], m['cli_ct'])        # only the CLI: this shim runs inside pytest
        # The relaunch: same directory, new launch, and the new shim's manifest.
        new = _spec('ap16')
        assert new['launch_id'] != old['launch_id']
        C.write_spec(sdir, new)
        newer = {'schema': shim.SCHEMA, 'launch_id': new['launch_id'], 'shim_pid': 4242,
                 'shim_ct': 1.0, 'cli_pid': 4243, 'cli_ct': 2.0}
        C.write_json_atomic(sdir / 'shim.json', newer)
        t.join(30)
        assert not t.is_alive(), 'the old shim never finished'
    finally:
        t.join(1)
    assert C.read_json(sdir / 'shim.json') == newer, 'the old shim wrote its manifest over the new one'
    assert not (sdir / 'exit.json').exists(), 'the old shim wrote an exit record into the new launch'
    assert 'now belongs to launch' in (sdir / 'shim.log').read_text(encoding='utf-8')


def test_a_shim_whose_directory_was_not_reused_still_writes_both(tracker, tmp_path):
    sdir = C.session_dir(tmp_path, 'ap16b')
    spec = _spec('ap16b', '--lines', '2', '--interval', '0.01')
    C.write_spec(sdir, spec)
    sh, t = _run(sdir)
    t.join(30)
    assert not t.is_alive()
    assert (C.read_json(sdir / 'shim.json') or {}).get('launch_id') == spec['launch_id']
    assert (C.read_json(sdir / 'exit.json') or {}).get('launch_id') == spec['launch_id']
    assert sh._superseded() is False


def test_an_unreadable_spec_is_not_taken_for_a_newer_launch(tmp_path):
    sdir = C.session_dir(tmp_path, 'ap16c')
    C.write_spec(sdir, _spec('ap16c'))
    sh = shim.Shim(str(sdir))
    sh._load_spec()
    (sdir / 'spec.json').write_text('{not json', encoding='utf-8')
    assert sh._superseded() is False
    (sdir / 'spec.json').unlink()
    assert sh._superseded() is False
