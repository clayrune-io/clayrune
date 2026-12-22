"""The desktop shortcut and a server that holds the port but does not answer
(2026-12-21). Every server here is a stand-in on a free port in a folder of its
own; the box is replaced, so no window opens and nothing is ended unasked."""
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='the Windows shortcut')

INSTALLER = Path(__file__).resolve().parent.parent / 'installer'
# The base interpreter: the venv's python.exe runs the real one as its child.
PYTHON = getattr(sys, '_base_executable', None) or sys.executable

SERVER = '''import socket, sys, time
port, answer_after = int(sys.argv[1]), float(sys.argv[2])
s = socket.create_server(('127.0.0.1', port))
print('up', flush=True)
time.sleep(answer_after)
while True:
    c, _ = s.accept()
    try:
        c.recv(4096)
        c.sendall(b'HTTP/1.0 200 OK\\r\\n\\r\\nok')
    except OSError:
        pass
    c.close()
'''


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@pytest.fixture()
def box(tmp_path):
    """The script as installed in a folder, with a box that notes what it asks."""
    home = tmp_path / 'Clay rune'
    (home / 'installer').mkdir(parents=True)
    shutil.copy(INSTALLER / 'server_check.py', home / 'installer')
    spec = importlib.util.spec_from_file_location('server_check_copy', home / 'installer/server_check.py')
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.ANSWER_S, m.STARTUP_S = 0.5, 0.0
    m.asked, m.told, m.click = [], [], lambda: False
    m.person_says_yes = lambda text: m.asked.append(text) or m.click()
    m.tell = m.told.append
    return m


@pytest.fixture()
def server():
    procs = []

    def start(folder, answer_after, name='server.py', python=PYTHON):
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(SERVER)
        port = _free_port()
        p = subprocess.Popen([str(python), name, str(port), str(answer_after)], executable=PYTHON, cwd=folder,
                             stdout=subprocess.PIPE)
        procs.append(p)
        assert p.stdout is not None and p.stdout.readline().strip() == b'up'
        return port, p

    yield start
    for p in procs:
        p.kill()
        p.wait(timeout=10)
        p.stdout.close()


def test_nobody_on_the_port_starts_a_server(box):
    assert box.check(_free_port()) == box.START
    assert not box.asked and not box.told


def test_a_server_that_answers_opens_the_window(box, server):
    port, p = server(box.ROOT, 0)
    assert box.check(port) == box.UP
    assert not box.asked and p.poll() is None


def test_a_slow_answer_on_the_second_try_counts(box, server):
    port, _ = server(box.ROOT, 2)
    box.ANSWER_S = 1.5
    assert box.check(port) == box.UP
    assert not box.asked


def test_no_leaves_the_silent_server_alone(box, server):
    port, p = server(box.ROOT, 600)
    assert box.check(port) == box.LEAVE
    assert box.asked == ['Clayrune is running but does not answer. Restart it?']
    assert p.poll() is None


def test_yes_ends_the_silent_server_and_starts_a_new_one(box, server):
    port, p = server(box.ROOT, 600)
    box.click = lambda: True
    assert box.check(port) == box.START
    assert len(box.asked) == 1 and p.wait(timeout=5) is not None
    assert box.holder(port) is None


def test_a_server_that_answers_again_by_the_click_is_not_ended(box, server):
    port, p = server(box.ROOT, 3)
    box.click = lambda: time.sleep(4) or True
    assert box.check(port) == box.UP
    assert len(box.asked) == 1 and p.poll() is None


@pytest.mark.parametrize('folder, name', [('other', 'server.py'), ('Clay rune', 'my_server.py')])
def test_somebody_else_on_the_port_is_named_and_never_ended(box, server, tmp_path, folder, name):
    port, p = server(tmp_path / folder, 600, name)
    box.click = lambda: True
    assert box.check(port) == box.LEAVE
    assert not box.asked and str(p.pid) in box.told[0]
    assert p.poll() is None


@pytest.fixture()
def from_a_lower_level(monkeypatch):
    """What Windows refuses the shortcut about a server that runs at a higher
    level, as the one of `clayrune-autostart.ps1 -Install -AtBoot` does."""
    import psutil

    def refused(self, *args, **kwargs):
        raise psutil.AccessDenied(self.pid)

    monkeypatch.setattr(psutil.Process, 'cwd', refused)
    monkeypatch.setattr(psutil.Process, 'wait', refused)


def test_yes_ends_the_silent_server_of_the_autostart(box, server, from_a_lower_level):
    port, p = server(box.ROOT, 600, python=box.ROOT / '.venv/Scripts/pythonw.exe')
    box.click = lambda: True
    assert box.check(port) == box.START
    assert len(box.asked) == 1 and not box.told
    assert p.wait(timeout=5) is not None


@pytest.mark.parametrize('python, name', [('python', 'server.py'), ('.venv/Scripts/pythonw.exe', 'my_server.py')])
def test_without_its_folder_a_server_is_ours_only_by_our_python(box, server, from_a_lower_level, python, name):
    port, p = server(box.ROOT, 600, name, box.ROOT / python if '/' in python else python)
    box.click = lambda: True
    assert box.check(port) == box.LEAVE
    assert not box.asked and str(p.pid) in box.told[0]
    assert p.poll() is None


def test_a_server_that_is_still_starting_is_waited_for(box, server):
    port, p = server(box.ROOT, 4)
    box.STARTUP_S = 60.0
    assert box.check(port) == box.UP
    assert not box.asked and p.poll() is None


# -- start.bat follows the answer --------------------------------------------

@pytest.fixture()
def shortcut(tmp_path):
    """start.bat in a folder of its own; check, window and server are stand-ins."""
    home = tmp_path / 'Clay rune'
    for d in ('installer', '.venv/Scripts', 'data/logs'):
        (home / d).mkdir(parents=True)
    bat = (INSTALLER / 'start.bat').read_bytes().replace(b'5199', b'1')
    # Any browser will do: the window is a stand-in, and no real tab may open.
    bat = bat.replace(b'set "MC_APPBROWSER="', b'set "MC_APPBROWSER=stand-in"')
    assert b'MC_APPBROWSER=stand-in' in bat
    (home / 'installer/start.bat').write_bytes(bat)
    (home / '.venv/Scripts/activate.bat').write_text(f'@set "PATH={Path(PYTHON).parent};%PATH%"\n')
    (home / 'installer/launch-app-window.ps1').write_text(
        "param($Browser, $IconPath)\nSet-Content (Join-Path $PSScriptRoot 'window') 'x'\n")
    (home / 'server.py').write_text("print('server started')\n")

    def run(answer):
        (home / 'installer/server_check.py').write_text(f'raise SystemExit({answer})\n')
        # A file, not a pipe: the window's process would keep a pipe open.
        subprocess.run(['cmd', '/c', str(home / 'installer/start.bat')], cwd=tmp_path, timeout=60, check=False,
                       env={**os.environ, 'CLAYRUNE_HIDDEN': '1'}, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return home

    return run


def _appears(path, seconds):
    end = time.time() + seconds
    while not path.exists() and time.time() < end:
        time.sleep(0.1)
    return path.exists()


def test_start_bat_opens_only_the_window_when_a_server_answers(shortcut):
    home = shortcut(10)
    assert _appears(home / 'installer/window', 30)
    assert not (home / 'data/logs/clayrune.log').exists()


@pytest.mark.parametrize('answer', [11, 1])
def test_start_bat_starts_a_server_when_there_is_none(shortcut, answer):
    home = shortcut(answer)
    assert 'server started' in (home / 'data/logs/clayrune.log').read_text()
    assert _appears(home / 'installer/window', 30)


def test_start_bat_does_nothing_after_a_no(shortcut):
    home = shortcut(12)
    assert not _appears(home / 'installer/window', 3)
    assert not (home / 'data/logs/clayrune.log').exists()


def test_start_bat_starts_although_the_log_is_held(shortcut, tmp_path):
    log = tmp_path / 'Clay rune/data/logs/clayrune.log'
    with open(log, 'a'):
        home = shortcut(11)
    assert 'server started' in (home / 'data/logs/clayrune-2.log').read_text()
