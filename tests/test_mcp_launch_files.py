"""SF6: a per-launch MCP settings file goes away with its own run, and what a
killed server left behind is swept at the next start. Temp directories only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from mc import agent_runtime as ar, agent_spawn
from mc import mcp_launch_config as files
from mc.blueprints import agent_routes
from test_session_mcp_launch import MCP

FILE_VENDORS = ('codex', 'goose', 'kiro')
DAY = 24 * 3600


@pytest.fixture
def homes(monkeypatch, tmp_path):
    temp = tmp_path / 'temp'
    temp.mkdir()
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex'))
    monkeypatch.setenv('KIRO_HOME', str(tmp_path / 'kiro'))
    monkeypatch.setattr(files.tempfile, 'gettempdir', lambda: str(temp))
    monkeypatch.setattr(agent_routes, 'DATA_DIR', tmp_path)  # a follow-up logs its delivery
    return tmp_path


def on_disk(root: Path) -> list[Path]:
    return sorted(root.rglob('clayrune-mcp-*'))


@pytest.fixture
def engine(homes, monkeypatch):
    """Real bridges, real spawn, real reader. The CLI is a Python process that
    waits for `go`, then exits."""
    go = homes / 'go'
    real_popen, real_run = subprocess.Popen, subprocess.run
    script = ('import os,sys,time\n'
              'end=time.time()+30\n'
              f'while not os.path.exists({str(go)!r}) and time.time()<end: time.sleep(0.02)\n')

    class Cli(real_popen):
        def __init__(self, cmd, **kw):
            if Path(str(cmd[0])).name not in FILE_VENDORS:
                super().__init__(cmd, **kw)
                return
            super().__init__([sys.executable, '-c', script], **kw)
            self.args = cmd

    def run(cmd, **kw):
        if Path(str(cmd[0])).name not in FILE_VENDORS:
            return real_run(cmd, **kw)
        rows = [{'name': 'native'}]
        if '--profile' in cmd:
            rows = [{'name': 'clayrune', 'enabled': True, 'transport':
                     json.loads(MCP)['mcpServers']['clayrune']}]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), '')

    monkeypatch.setattr(subprocess, 'Popen', Cli)
    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setattr(ar, '_guardrail_codex_hook_args', lambda **kw: [])
    monkeypatch.setattr(ar, '_codex_fence_self_test', lambda: (True, 'stub'))
    monkeypatch.setattr(ar.CodexRuntime, '_gate_model', lambda self, m: (m, ''))
    monkeypatch.setattr(ar.CodexRuntime, 'retry_without_model', lambda *a: False)

    def start(vendor):
        rt = type(ar.get_runtime(vendor))()
        monkeypatch.setattr(rt, 'resolve_binary', lambda: Path(vendor))
        session = {'trigger_type': 'manual', 'log_lines': []}
        handle = rt.dispatch(project_path=str(homes), project_id='p', task='task',
                             session_dict=session, mcp_config_json=MCP)
        return rt, handle, session
    yield start, go
    go.touch()


def wait_for(check):
    end = time.monotonic() + 20
    while not check() and time.monotonic() < end:
        time.sleep(0.02)
    return check()


@pytest.mark.parametrize('vendor', FILE_VENDORS)
def test_file_lives_as_long_as_its_run(engine, homes, vendor):
    start, go = engine
    rt, handle, session = start(vendor)
    first = session['proc']
    assert len(on_disk(homes)) == 1 and first.poll() is None
    go.touch()
    first.wait(20)
    assert wait_for(lambda: not on_disk(homes)), 'the settings file outlived its run'

    # A follow-up is a new process with a file of its own.
    go.unlink()
    rt.write_followup(handle, 'next')
    assert len(on_disk(homes)) == 1 and session['proc'].poll() is None
    go.touch()
    assert wait_for(lambda: not on_disk(homes))


@pytest.mark.parametrize('vendor', FILE_VENDORS)
def test_one_run_ending_leaves_another_runs_file(engine, homes, vendor):
    start, go = engine
    start(vendor)
    mine = on_disk(homes)
    other = files.private_json({'fixture': 1}) if vendor == 'goose' else None
    start(vendor)
    both = on_disk(homes)
    assert len(both) == len(mine) + 1 + (other is not None)
    ended = next(path for path in both if path not in mine and path != other)
    files.run_ended(['cli', '--profile', ended.name.split('.')[0]])
    assert on_disk(homes) == sorted(set(both) - {ended})


@pytest.mark.parametrize('vendor', FILE_VENDORS)
@pytest.mark.parametrize('where', ['before_spawn', 'spawn_refused'])
def test_refused_launch_leaves_no_file(engine, homes, monkeypatch, vendor, where):
    start, _go = engine
    if where == 'before_spawn':
        def refuse(*a, **kw):
            assert on_disk(homes), 'the launch was refused before the bridge ran'
            raise ar.vendor_fence.VendorFenceError('refused')
        monkeypatch.setattr(ar.vendor_fence, 'prepare_env', refuse)
    else:
        def missing(*a, **kw):
            assert on_disk(homes)
            raise FileNotFoundError('no such executable')
        monkeypatch.setattr(agent_spawn.subprocess, 'Popen', missing)
    with pytest.raises((ar.vendor_fence.VendorFenceError, OSError)):
        start(vendor)
    assert on_disk(homes) == []


def test_a_spawn_that_may_have_left_a_process_keeps_its_file(homes):
    with pytest.raises(RuntimeError):
        with files.discard_if_not_started():
            path = files.private_json({'fixture': 1})
            files.mark_started(['goose', '--recipe', str(path)])
            raise RuntimeError('unknown state')
    assert path.exists()
    files.run_ended(['goose', '--recipe', str(path)])
    assert not path.exists()


def test_exit_hook_spares_a_run_that_outlives_the_server(homes):
    plain, survivor = files.private_json({}), files.private_json({})
    files.mark_started(['goose', str(plain)])
    files.mark_started(['goose', str(survivor)], survives=True)
    files._cleanup()
    assert not plain.exists() and survivor.exists()
    files.run_ended(['goose', str(survivor)])


# ── startup sweep ───────────────────────────────────────────────────────────

def leftover(directory: Path, name: str, age: float) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text('fixture', encoding='utf-8')
    when = time.time() - age
    os.utime(path, (when, when))
    return path


def test_sweep_deletes_only_our_old_unused_files(homes):
    from mc.mcp_launch_sweep import sweep
    codex, kiro, temp = homes / 'codex', homes / 'kiro' / 'agents', homes / 'temp'
    gone = [leftover(codex, 'clayrune-mcp-aaaa_111.config.toml', 2 * DAY),
            leftover(kiro, 'clayrune-mcp-bbbb_222.json', 2 * DAY),
            leftover(temp, 'clayrune-mcp-cccc_333.json', 2 * DAY)]
    kept = [leftover(codex, 'clayrune-mcp-live_111.config.toml', 30 * DAY),
            leftover(kiro, 'clayrune-mcp-live_222.json', 30 * DAY),
            leftover(temp, 'clayrune-mcp-live_333.json', 30 * DAY),
            leftover(codex, 'clayrune-mcp-fresh_11.config.toml', DAY - 600),
            leftover(codex, 'config.toml', 90 * DAY),
            leftover(codex, 'auth.json', 90 * DAY),
            leftover(codex, 'clayrune-mcp-mine.config.toml', 90 * DAY),
            leftover(codex, 'clayrune-mcp-aaaa_111.config.toml.bak', 90 * DAY),
            leftover(codex, 'clayrune-mcp-aaaa_444.json', 90 * DAY),
            leftover(kiro, 'my-agent.json', 90 * DAY),
            leftover(codex / 'sub', 'clayrune-mcp-aaaa_555.config.toml', 90 * DAY)]
    (codex / 'clayrune-mcp-aaaa_666.config.toml').mkdir()
    running = ['codex exec --profile clayrune-mcp-live_111 --json',
               'kiro-cli chat --agent clayrune-mcp-live_222',
               f'goose run --recipe {temp / "clayrune-mcp-live_333.json"}', 'notepad']
    assert sweep(running=lambda: running) == (3, 3)
    assert not any(path.exists() for path in gone)
    assert all(path.read_text(encoding='utf-8') == 'fixture' for path in kept)
    assert (codex / 'clayrune-mcp-aaaa_666.config.toml').is_dir()


def test_sweep_deletes_nothing_when_processes_cannot_be_listed(homes):
    from mc.mcp_launch_sweep import sweep
    path = leftover(homes / 'codex', 'clayrune-mcp-aaaa_111.config.toml', 2 * DAY)
    assert sweep(running=lambda: None) == (0, 1)
    assert path.exists()


def test_sweep_does_not_list_processes_without_leftovers(homes):
    from mc.mcp_launch_sweep import sweep
    assert sweep(running=lambda: pytest.fail('listed processes for nothing')) == (0, 0)


def test_unreadable_engine_process_means_unknown(monkeypatch):
    from mc import mcp_launch_sweep as sweep_mod, process_sweep
    rows = [{'name': 'codex.exe', 'cmdline': None}, {'name': 'python.exe', 'cmdline': 'python x'},
            {'name': 'codex-windows-sandbox-service.exe', 'cmdline': None}]  # never shows its arguments
    monkeypatch.setattr(sweep_mod.sys, 'platform', 'win32')
    monkeypatch.setattr(process_sweep, 'list_processes', lambda: rows)
    assert sweep_mod.command_lines() is None
    rows[0]['cmdline'] = 'codex exec'
    assert sweep_mod.command_lines() == ['codex exec', 'python x', '']
    monkeypatch.setattr(process_sweep, 'list_processes', lambda: None)
    assert sweep_mod.command_lines() is None


def test_sweep_sees_a_real_running_process_and_logs_no_content(homes, monkeypatch):
    from mc import mcp_launch_sweep as sweep_mod
    lines: list[str] = []
    monkeypatch.setattr(sweep_mod, '_log', lambda msg, **kw: lines.append(msg))
    used = leftover(homes / 'codex', 'clayrune-mcp-live_777.config.toml', 2 * DAY)
    free = leftover(homes / 'codex', 'clayrune-mcp-aaaa_777.config.toml', 2 * DAY)
    proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)',
                             '--profile', 'clayrune-mcp-live_777'])
    try:
        assert sweep_mod.sweep() == (1, 1)
        assert used.exists() and not free.exists()
    finally:
        proc.kill()
        proc.wait()
    assert sweep_mod.sweep() == (1, 0)
    assert not used.exists()
    assert lines and not any('fixture' in line for line in lines)


def test_a_killed_server_is_cleaned_up_by_the_next_start(homes):
    """The measured fault: no exit hook runs, so the file stays for good."""
    root = Path(__file__).resolve().parents[1]
    code = ('import os\nfrom pathlib import Path\n'
            'from mc.mcp_launch_config import private_text\n'
            "private_text('fixture', Path(os.environ['CODEX_HOME']), '.config.toml')\n"
            'os._exit(1)\n')
    subprocess.run([sys.executable, '-c', code], cwd=root, timeout=60)
    (path,) = on_disk(homes)
    from mc.mcp_launch_sweep import sweep
    assert sweep(running=lambda: ['x']) == (0, 0), 'a file this fresh may be in use'
    assert sweep(running=lambda: ['x'], now=time.time() + 2 * DAY) == (1, 0)
    assert not path.exists()


def test_server_boot_starts_the_sweep_in_the_background():
    source = (Path(__file__).resolve().parents[1] / 'server.py').read_text(encoding='utf-8')
    assert 'threading.Thread(target=_mcp_launch_sweep.sweep, daemon=True' in source
