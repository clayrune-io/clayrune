"""Only a real server starts the remote-access connector, and it ends with it.

2026-12-20: 25 cloudflared programs ran on one machine, all on the operator's
tunnel, one of them the server's. Loading `mc_remote` started one, and any
process that asked the browser pane "is this our own address?" loaded it.

Nothing here starts a real cloudflared or reads a real key: the part that would
start the tunnel is a stub, homes are temporary, and the connector is a small
Python stand-in.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FAKE_KEY = "fake-key-for-this-test-only"

# Runs first in every child: the real mc_remote package, with a stub in place
# of the module that starts the tunnel. `calls` counts the requests to start.
STUB = r'''
import json, sys, time, types
calls = []
stub = types.ModuleType("mc_remote.tunnel_supervisor")
stub.maybe_start = lambda **kw: calls.append("maybe_start") or False
stub.ensure_connected = lambda **kw: calls.append("ensure_connected") or False
class _Sup:
    def status(self): return {"running": False, "online": False}
    def stop(self, **kw): pass
stub.get = lambda: _Sup()
sys.modules["mc_remote.tunnel_supervisor"] = stub
'''

LOAD = STUB + r'''
import mc_remote
from mc.blueprints import remote_routes
from mc.blueprints import browser_routes
own = browser_routes._is_clayrune_own_origin("https://example.com/")
time.sleep(0.5)
import mc_remote_iface
print("RESULT " + json.dumps({"calls": calls, "own": own,
      "provider": mc_remote_iface.get_provider() is not None}))
'''

# The real server.boot(), with programs and the network refused so that no
# other start-up part can reach anything outside this child.
BOOT = STUB + r'''
import os, socket, subprocess
def _blocked(*a, **k):
    raise RuntimeError("blocked by test")
class _NoPopen(subprocess.Popen):
    def __init__(self, *a, **k): _blocked()
subprocess.Popen = _NoPopen
subprocess.run = subprocess.call = os.system = _blocked
socket.socket.connect = socket.socket.connect_ex = socket.socket.sendto = _blocked
import server
loaded = list(calls)
server.boot(check_port=False)
time.sleep(1)
print("RESULT " + json.dumps({"loaded": loaded, "calls": calls}), flush=True)
os._exit(0)
'''


def _child(code, tmp_path, *, switch=None, port=None):
    home = tmp_path / "home"
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT),
           "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
           "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
           "HOME": str(home), "USERPROFILE": str(home),
           "APPDATA": str(home / "appdata"), "LOCALAPPDATA": str(home / "local"),
           "TEMP": str(tmp_path / "temp"), "TMP": str(tmp_path / "temp"),
           "CLAYRUNE_HOME": str(home / ".clayrune"),
           "MC_DATA_DIR": str(tmp_path / "mc-data")}
    for key in ("HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "MC_DATA_DIR"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    (tmp_path / "mc-data" / "config.json").write_text(json.dumps({
        "projects_base": str(tmp_path / "projects"), "question_channel": "off",
        "keep_awake_enabled": False}), encoding="utf-8")
    if switch is not None:
        env["MC_REMOTE_ENABLED"] = switch
    if port is not None:
        env["MC_PORT"] = port
    done = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, stdin=subprocess.DEVNULL)
    lines = [x for x in done.stdout.splitlines() if x.startswith("RESULT ")]
    assert lines, (done.returncode, done.stdout[-2000:], done.stderr[-2000:])
    return json.loads(lines[-1][len("RESULT "):])


def test_loading_the_package_and_asking_for_our_own_address_start_nothing(tmp_path):
    got = _child(LOAD, tmp_path)
    assert got["calls"] == []
    assert got["own"] is False
    assert got["provider"] is True      # Settings still finds the provider


def test_boot_starts_the_connector_exactly_once(tmp_path):
    got = _child(BOOT, tmp_path)
    assert got["loaded"] == []          # loading the server is not booting it
    assert got["calls"] == ["maybe_start"]


def test_boot_starts_nothing_with_the_switch_off(tmp_path):
    got = _child(BOOT, tmp_path, switch="0")
    assert got == {"loaded": [], "calls": []}


def test_a_second_server_on_another_port_starts_nothing(tmp_path):
    # The tunnel goes to 5199 only, and starting one ends the real server's.
    got = _child(BOOT, tmp_path, port="5300")
    assert got == {"loaded": [], "calls": []}


def test_the_dev_stub_keeps_the_real_connector_off(monkeypatch):
    import mc_remote
    from mc.blueprints import remote_routes
    monkeypatch.setattr(mc_remote, "start_connector", lambda: pytest.fail("started"))
    monkeypatch.setattr(remote_routes, "_dev_stub_active", True, raising=False)
    remote_routes.start_remote_connector(5199)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    from mc_remote import cloudflared as cf
    monkeypatch.setattr(cf, "_PID_LEDGER", tmp_path / "pids.json")
    monkeypatch.setattr(cf, "ensure_binary", lambda path=None: path)
    monkeypatch.setattr(cf.updater, "track_running", lambda *a: None)
    return cf, cf.CloudflaredProcess(binary_path=str(tmp_path / "cloudflared"))


def test_the_key_is_in_the_environment_never_in_the_arguments(manager, monkeypatch, caplog):
    cf, proc = manager
    seen = []

    def popen(args, **kwargs):
        seen.append((args, kwargs))
        return SimpleNamespace(pid=123456, poll=lambda: None, stdout=None)

    monkeypatch.setattr(cf.subprocess, "Popen", popen)
    monkeypatch.setattr(cf, "_tie_to_this_process", lambda pid: None)
    with caplog.at_level("DEBUG"):
        proc.start(FAKE_KEY)
    (args, kwargs), = seen
    assert not any(FAKE_KEY in str(a) for a in args) and "--token" not in args
    assert kwargs["env"]["TUNNEL_TOKEN"] == FAKE_KEY
    assert kwargs["env"].get("PATH") == os.environ.get("PATH")
    assert "TUNNEL_TOKEN" not in os.environ     # agents must not inherit it
    assert FAKE_KEY not in caplog.text


def test_the_key_is_masked_if_cloudflared_prints_it(manager, caplog):
    _cf, proc = manager
    proc._token = FAKE_KEY
    proc._proc = SimpleNamespace(stdout=io.StringIO(f"ERR failed to use {FAKE_KEY}\n"))
    with caplog.at_level("DEBUG"):
        proc._read_output_loop()
    assert FAKE_KEY not in caplog.text and "failed to use ***" in caplog.text
    assert FAKE_KEY not in proc.last_error()


def test_no_job_object_does_not_cost_the_tunnel(manager, monkeypatch):
    cf, proc = manager
    from mc import windows_process_job as jobs

    def broken(*a, **k):
        raise OSError("no job")

    monkeypatch.setattr(jobs, "create_for", broken)
    monkeypatch.setattr(cf.subprocess, "Popen", lambda *a, **k: SimpleNamespace(
        pid=123456, poll=lambda: None, stdout=None))
    monkeypatch.setattr(cf, "reap_orphans", lambda: 0)
    proc.start(FAKE_KEY)
    assert proc.is_alive() and cf._ledger_read() == [123456]


# ── Ending with the server ───────────────────────────────────────────────────
# Python runs the file named by its first argument, and the connector's first
# argument is "tunnel", so a script of that name is the stand-in connector.
STANDIN = r'''
import json, os, sys, time
with open("standin.tmp", "w") as fh:
    json.dump({"pid": os.getpid(), "argv": sys.argv,
               "key": os.environ.get("TUNNEL_TOKEN")}, fh)
os.replace("standin.tmp", "standin.json")
time.sleep(60)
'''

PARENT = r'''
import sys, time
from pathlib import Path
from mc_remote import cloudflared as cf
cf._PID_LEDGER = Path("pids.json").resolve()
cf.ensure_binary = lambda path=None: path
proc = cf.CloudflaredProcess(binary_path=sys.argv[1])
proc.start(sys.argv[2])
if sys.argv[3] == "stop":
    while not Path("standin.json").exists():
        time.sleep(0.05)
    proc.stop()
    print("STOPPED", proc.is_alive(), proc._job is None, cf._ledger_read(), flush=True)
time.sleep(60)
'''


def _alive(pid):
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(0x00100000, False, pid)      # SYNCHRONIZE
    if not handle:
        return False
    try:
        return k.WaitForSingleObject(handle, 0) == 0x102    # WAIT_TIMEOUT
    finally:
        k.CloseHandle(handle)


def _until(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def _run_parent(tmp_path, mode):
    # The base interpreter: a venv's python.exe starts a second process, and
    # both the kill and the pid must be about the one that matters.
    python = getattr(sys, "_base_executable", None) or sys.executable
    (tmp_path / "tunnel").write_text(STANDIN, encoding="utf-8")
    env = dict(os.environ, MC_REMOTE_ENABLED="0", HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               PYTHONPATH=os.pathsep.join([str(ROOT), *[p for p in sys.path if p]]))
    parent = subprocess.Popen([python, "-c", PARENT, python, FAKE_KEY, mode], cwd=str(tmp_path),
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    said = []

    def read():
        # Windows can refuse a file for a moment right after it was put in place.
        try:
            said.append(json.loads((tmp_path / "standin.json").read_text(encoding="utf-8")))
        except OSError:
            return False
        return True

    if not _until(read):
        parent.kill()
        pytest.fail("stand-in never started: " + parent.communicate()[0][-2000:])
    return parent, said[0]


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only; "
                    "other systems use the PID ledger (test_cloudflared_reaper.py)")
def test_the_connector_ends_when_its_server_is_killed_hard(tmp_path):
    parent, standin = _run_parent(tmp_path, "run")
    try:
        assert standin["argv"] == ["tunnel", "--no-autoupdate", "run"]
        assert standin["key"] == FAKE_KEY
        assert _alive(standin["pid"])
        parent.kill()       # TerminateProcess: no atexit, no cleanup code
        parent.wait(10)
        assert _until(lambda: not _alive(standin["pid"]), 10)
    finally:
        parent.kill()
        parent.communicate()


@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")
def test_a_normal_stop_still_ends_the_connector_and_drops_the_job(tmp_path):
    parent, standin = _run_parent(tmp_path, "stop")
    try:
        assert parent.stdout.readline().strip() == "STOPPED False True []"
        assert not _alive(standin["pid"])
    finally:
        parent.kill()
        parent.communicate()
