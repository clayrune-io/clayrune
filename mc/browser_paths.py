"""Browser storage roots, isolated only for non-packaged sandbox instances."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def is_profile_child(path: str | None, root: str) -> bool:
    """A real, direct child of the pane profile root, even before creation."""
    if not path or not os.path.isabs(path):
        return False
    child = Path(os.path.abspath(path))
    folder = Path(os.path.abspath(root))
    if child.parent != folder:
        return False
    try:
        resolved_root = folder.parent.resolve() / folder.name
        return folder.resolve() == resolved_root and child.resolve() == resolved_root / child.name
    except (OSError, RuntimeError):
        return False


def browser_home() -> str:
    """Keep saved sign-ins in their legacy home for normal and frozen apps.

    app.py always sets MC_DATA_DIR for packaged installs. Treating that as
    sandbox isolation would silently switch every packaged user's profiles
    to an empty directory on update. Only a non-frozen server with an explicit
    data root uses instance storage; guardrail_hooks.clayrune_home has a
    different contract and must continue honouring MC_DATA_DIR when frozen.
    """
    data_dir = os.environ.get('MC_DATA_DIR')
    if data_dir and not getattr(sys, 'frozen', False):
        return os.path.abspath(os.path.join(data_dir, '.clayrune'))
    return os.path.join(os.path.expanduser('~'), '.clayrune')
