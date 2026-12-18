"""Proprietary server code must not come back into this public repository.

`control_plane/` was removed in 2026-12. Branches cut before that still carry it,
so a merge can quietly add files back. This reads the git index, not the disk: an
updated install may keep an empty or `__pycache__`-only leftover directory.
"""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = ['control_plane', '.github/workflows/deploy-control-plane.yml']


def test_no_proprietary_server_code_is_tracked():
    if not (ROOT / '.git').exists():
        pytest.skip('not a git checkout')
    out = subprocess.run(['git', 'ls-files', '--', *FORBIDDEN], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert out.split() == []
