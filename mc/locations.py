"""Resolve Clayrune's existing storage roots without importing the application."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_CLAYRUNE_DIR = '.clayrune'
_SOURCE_ROOT = Path(__file__).resolve().parents[1]


def default_projects_folder() -> Path:
    """The real default for automatically created project workspaces."""
    return Path.home() / 'MissionControl'


def projects_folder(configured: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the configured workspace base or the current default."""
    if configured:
        return Path(configured)
    test_root = os.environ.get('MC_TEST_PROJECTS_DIR')
    return Path(test_root) if test_root else default_projects_folder()


def profile_home() -> Path:
    """The legacy profile lookup used by the vault and MCP installer."""
    return Path(os.environ.get('USERPROFILE') or os.environ.get('HOME') or str(Path.home()))


def legacy_clayrune_home(home: Path | None = None) -> Path:
    """The fixed home directory for stores that predate CLAYRUNE_HOME."""
    return (Path.home() if home is None else home) / _CLAYRUNE_DIR


def clayrune_home() -> Path:
    """Operator state, with the vault's historical override and home lookup."""
    override = os.environ.get('CLAYRUNE_HOME')
    return Path(override) if override else legacy_clayrune_home(profile_home())


def hook_home() -> Path:
    """Hook configs follow MC_DATA_DIR, including in packaged apps."""
    override = os.environ.get('MC_DATA_DIR')
    return Path(override) / _CLAYRUNE_DIR if override else legacy_clayrune_home()


def browser_home() -> str:
    """Browser storage follows MC_DATA_DIR only in source runs."""
    override = os.environ.get('MC_DATA_DIR')
    if override and not getattr(sys, 'frozen', False):
        return os.path.abspath(os.path.join(override, _CLAYRUNE_DIR))
    return os.path.join(os.path.expanduser('~'), _CLAYRUNE_DIR)


def source_data_root(default: Path | None = _SOURCE_ROOT, *,
                     allow_empty_override: bool = False) -> Path:
    """Resolve MC_DATA_DIR, with None selecting the working-directory fallback."""
    override = os.environ.get('MC_DATA_DIR')
    if override is not None and (override or allow_empty_override):
        return Path(override)
    return Path.cwd() if default is None else default


def _frozen_data_root() -> Path:
    return Path(os.environ.get('APPDATA', str(Path.home()))) / 'MissionControl'


def data_root() -> Path:
    """Resolve the worker data root from a nonempty override or its install."""
    override = os.environ.get('MC_DATA_DIR')
    if override:
        return Path(override)
    return _frozen_data_root() if getattr(sys, 'frozen', False) else _SOURCE_ROOT


def app_data_root(source_root: Path, *, desktop: bool = False) -> Path:
    """Preserve the desktop launcher and direct server entry-point rules."""
    if getattr(sys, 'frozen', False):
        return source_data_root(_frozen_data_root(), allow_empty_override=True)
    return source_root if desktop else source_data_root(source_root)
