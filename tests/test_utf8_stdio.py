"""Agent processes get PYTHONIOENCODING=utf-8, and Windows installs get tzdata.

Without them, a piped Python on Windows writes cp1252 ('charmap' codec can't
encode character) and `ZoneInfo('America/New_York')` finds no database.
"""
import re
import sys
import threading
from pathlib import Path

import pytest

from mc import agent_jobs, launch_marker, provider_env_scope
from mc import agent_spawn

ROOT = Path(__file__).resolve().parent.parent
TEXT = '\u2192 caf\u00e9'   # U+2192 has no cp1252 encoding
CHILD = [sys.executable, '-c', 'print("\\u2192 caf\\u00e9")']
FLAG_OFF = {'agent_survive_restart_enabled': False}


@pytest.fixture(autouse=True)
def bare_env(monkeypatch):
    """The server's environment as it is when started by `python server.py`."""
    monkeypatch.delenv('PYTHONIOENCODING', raising=False)
    monkeypatch.delenv('PYTHONUTF8', raising=False)


def _run(tmp_path, session_id, env):
    proc = agent_spawn.spawn_engine_proc(CHILD, session_id=session_id, engine='test', cwd=str(tmp_path),
                                         env=env, cfg=FLAG_OFF, root=tmp_path / 'shims')
    out = proc.stdout.read()
    proc.stdout.close()
    return proc.wait(timeout=60), out


@pytest.mark.parametrize('session_id', [None, 'utf8-session'])
def test_python_child_of_an_agent_launch_prints_non_ascii(tmp_path, session_id):
    rc, out = _run(tmp_path, session_id, None)
    assert (rc, out.strip()) == (0, TEXT), out


def test_callers_own_value_is_kept(tmp_path):
    import os
    env = {**os.environ, 'PYTHONIOENCODING': 'ascii:backslashreplace'}
    rc, out = _run(tmp_path, 'utf8-own', env)
    assert (rc, out.strip()) == (0, '\\u2192 caf\\xe9')
    assert env['PYTHONIOENCODING'] == 'ascii:backslashreplace'


def test_spawn_does_not_mutate_the_callers_env(tmp_path):
    import os
    env = dict(os.environ)
    _run(tmp_path, None, env)
    assert 'PYTHONIOENCODING' not in env
    assert 'PYTHONIOENCODING' not in os.environ


@pytest.mark.parametrize('interactive', [False, True])
def test_shim_launches_carry_it(tmp_path, monkeypatch, interactive):
    """Flag ON: the env handed to the shim (oneshot and interactive) has it."""
    from mc import agent_shim_adopt, agent_shim_client, agent_spawn_interactive
    seen = {}

    class Stop(Exception):
        pass

    def capture(*a, **kw):
        seen['env'] = kw['env']
        raise Stop()

    monkeypatch.setattr(agent_shim_adopt, 'ensure_checkpointer', lambda cfg: None)
    monkeypatch.setattr(agent_shim_client, 'launch', capture)
    monkeypatch.setattr(agent_spawn_interactive, 'spawn_interactive', capture)
    with pytest.raises(Stop):
        agent_spawn.spawn_engine_proc(CHILD, session_id='utf8-shim', engine='test', interactive=interactive,
                                      cfg={'agent_survive_restart_enabled': True}, root=tmp_path)
    assert seen['env']['PYTHONIOENCODING'] == 'utf-8'


def test_claude_env_builders_carry_it():
    """Claude launches outside the factory (condense, one-shots, the hook
    follow-up in server.py) build their env with one of these two."""
    assert launch_marker.launch_env('manual')['PYTHONIOENCODING'] == 'utf-8'
    assert provider_env_scope.claude_child_env()['PYTHONIOENCODING'] == 'utf-8'
    own = {'PYTHONIOENCODING': 'latin-1'}
    assert launch_marker.launch_env('manual', base=own)['PYTHONIOENCODING'] == 'latin-1'
    assert provider_env_scope.claude_child_env(own)['PYTHONIOENCODING'] == 'latin-1'


def test_background_job_command_prints_non_ascii(tmp_path):
    done = threading.Event()
    result = {}

    def complete(r):
        result.update(r)
        done.set()

    python = Path(sys.executable).as_posix()
    agent_jobs.start_job(project_id='p', session_id='s', cwd=str(tmp_path), timeout_minutes=1,
                         command=f'"{python}" -c "print(chr(0x2192))"', shell='bash',
                         log_dir=tmp_path / 'logs', on_complete=complete)
    assert done.wait(60)
    log = Path(result['log_path']).read_bytes().decode('utf-8', errors='replace')
    assert (result['exit_code'], log.strip()) == (0, '\u2192'), log


def test_requirements_install_tzdata_on_windows_only():
    lines = (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
    tz = [ln for ln in lines if re.match(r'\s*tzdata\b', ln)]
    assert len(tz) == 1, tz
    assert re.search(r';\s*sys_platform\s*==\s*"win32"\s*$', tz[0]), tz[0]
