"""An install whose package sync failed must still boot: boot is what retries it."""
import importlib.util
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('build_requirements', REPO / 'installer/build_requirements.py')
assert _spec and _spec.loader
req = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(req)

_BLOCKED = '''
import sys
sys.modules['psutil'] = None
sys.modules['zstandard'] = None
import mc.agent_runtime, mc.codex_text_transform as t
from pathlib import Path
t._sweep(Path(sys.argv[1]))
print('ok')
'''


def test_runtime_imports_and_sweeps_nothing_without_psutil(tmp_path):
    left = tmp_path / 'clayrune-codex-transform-left'
    left.mkdir()
    done = subprocess.run([sys.executable, '-c', _BLOCKED, str(tmp_path)], cwd=REPO,
                          capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip().endswith('ok')
    assert left.is_dir()


def test_no_server_module_imports_psutil_at_the_top():
    found = [p.name for p in (REPO / 'mc').rglob('*.py')
             for line in p.read_text(encoding='utf-8').splitlines()
             if line.startswith(('import psutil', 'from psutil'))]
    assert found == []


def test_build_check_names_absent_and_old_packages(tmp_path, monkeypatch):
    listed = tmp_path / 'requirements.txt'
    listed.write_text('# note\nflask>=3\npsutil>=5.9.0\npythonnet>=3\n'
                      'pywinpty>=3; sys_platform == "nowhere"\nzstandard>=0.23  # why\n', encoding='utf-8')

    def version(name):
        if name == 'psutil':
            raise req.metadata.PackageNotFoundError(name)
        return {'flask': '3.1.3', 'zstandard': '0.10'}[name]

    monkeypatch.setattr(req.metadata, 'version', version)
    assert req.missing(listed) == ['psutil>=5.9.0 (not installed)', 'zstandard>=0.23 (found 0.10)']


def test_spec_runs_the_check_before_building():
    spec = (REPO / 'installer/build-macos.spec').read_text(encoding='utf-8')
    assert spec.index('_check_requirements(REPO_ROOT)') < spec.index('\na = Analysis(')
