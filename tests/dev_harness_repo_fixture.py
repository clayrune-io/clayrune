"""Disposable Git baselines for developer harness tests."""
from pathlib import Path
import shutil
import subprocess

import pytest

_REPO_SEED = pytest.StashKey[Path]()


def git(repo, *args):
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True,
                            stdin=subprocess.DEVNULL, check=True)
    return result.stdout.decode('utf-8').strip()


def _build_repo_seed(tmp_path_factory):
    root = tmp_path_factory.mktemp('dev_harness_seed')
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'config', 'user.name', 'Fixture')
    git(root, 'config', 'user.email', 'fixture@localhost')
    git(root, 'config', 'core.autocrlf', 'false')
    (root / '.gitignore').write_text('.clayrune/\n__pycache__/\n*.out\n', encoding='utf-8')
    (root / 'app.py').write_text('value = 1\n', encoding='utf-8')
    git(root, 'add', '.gitignore', 'app.py')
    git(root, 'commit', '-qm', 'baseline')
    return root


@pytest.fixture
def repo(request, tmp_path, tmp_path_factory):
    module = request.node.getparent(pytest.Module)
    if _REPO_SEED not in module.stash:
        module.stash[_REPO_SEED] = _build_repo_seed(tmp_path_factory)
    return shutil.copytree(module.stash[_REPO_SEED], tmp_path, dirs_exist_ok=True)
