"""Read-only project composition entry point for import and offline callers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mc import agent_runtime
from mc.codex_app_projects import read_app_projects
from mc.project_compose_cache import open_cache
from mc.project_compose_cards import ScanCancelled
from mc.project_compose_grouping import Composition, Folders, group_by_facts
from mc.project_compose_inventory import Inventory, ScanProgress, inventory
from mc.project_compose_model import refine


@dataclass(frozen=True)
class ComposeResult:
    inventory: Inventory
    composition: Composition


def compose_projects(*, provider: str = '', model: str = '', max_calls: int = 12,
                     claude_root: Path | None = None, codex_root: Path | None = None,
                     cache_path: Path | None = None,
                     cancelled: Callable[[], bool] = lambda: False,
                     progress: Callable[[ScanProgress], None] = lambda update: None) -> ComposeResult:
    """Build a composition. A provider is supplied only after the user's opt-in."""
    codex_root = codex_root if codex_root is not None else agent_runtime._CODEX_HOME
    folders = Folders()
    with open_cache(cache_path) as cache:
        chats = inventory(claude_root=claude_root, codex_root=codex_root, cache=cache,
                          cancelled=cancelled, progress=progress)
        if cancelled():
            raise ScanCancelled
        apps = read_app_projects(codex_root.parent, include_assignments=True)
        composition = group_by_facts(chats, apps, folders=folders)
        if provider:
            composition = refine(chats, composition, provider=provider, model=model, max_calls=max_calls,
                                 cache=cache, folders=folders, cancelled=cancelled, progress=progress)
        return ComposeResult(chats, composition)
