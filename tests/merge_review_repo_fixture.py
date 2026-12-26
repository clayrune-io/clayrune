"""Independent real Git repositories for merge-review tests."""
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

_REPO_SEED = pytest.StashKey[Path]()


def git(cwd, *args, check=True):
    result = subprocess.run(['git', *args], cwd=str(cwd), capture_output=True,
                            text=True, stdin=subprocess.DEVNULL)
    if check and result.returncode != 0:
        raise RuntimeError(f'git {" ".join(args)}: {result.stderr.strip()}')
    return result.stdout.strip()


def _build_repo_seed(tmp_path_factory):
    root = tmp_path_factory.mktemp('merge_review_seed')
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'config', 'user.email', 't@t.local')
    git(root, 'config', 'user.name', 'T')
    (root / 'app.py').write_text('def one():\n    return "orig one"\n', encoding='utf-8')
    (root / 'other.py').write_text('X = 1\n', encoding='utf-8')
    (root / '.gitignore').write_text('.clayrune/\n', encoding='utf-8')
    git(root, 'add', '.')
    git(root, 'commit', '-q', '-m', 'baseline')
    return root


@pytest.fixture
def repo(request, tmp_path_factory):
    module = request.node.getparent(pytest.Module)
    if _REPO_SEED not in module.stash:
        module.stash[_REPO_SEED] = _build_repo_seed(tmp_path_factory)
    # A short path leaves room for Git worktrees and the copied hook packages.
    with TemporaryDirectory(prefix='mrg_test_', ignore_cleanup_errors=True) as folder:
        yield shutil.copytree(module.stash[_REPO_SEED], Path(folder), dirs_exist_ok=True)


def copy_hook_sources(source, repo):
    # The real checker imports both packages, including steward.fence through
    # the native landing code. Copy the packages as they are in the checkout.
    for package in ('mc', 'steward'):
        shutil.copytree(source / package, repo / package,
                        ignore=shutil.ignore_patterns('__pycache__'))
    for rel in ('tools/merge-review-check.py', 'tools/install-merge-review-hook.sh',
                'tools/git-hooks/pre-merge-commit', 'tools/git-hooks/commit-msg'):
        destination = repo / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source / rel, destination)
