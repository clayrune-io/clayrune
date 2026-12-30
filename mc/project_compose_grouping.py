"""Group chats using explicit app membership and ordinary workspace folders."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from mc.codex_app_projects import AppProjects
from mc.codex_projects_scan import _is_chat_folder
from mc.media_path_safety import has_network_or_device_prefix
from mc.project_compose_inventory import Chat, Inventory
from mc.project_compose_redaction import excerpt
from mc.project_import_scan import FolderFilters, folder_key


@dataclass(frozen=True)
class Group:
    chats: tuple[str, ...]
    name: str
    about: str = ''
    reason: str = 'folder'


@dataclass
class Composition:
    groups: list[Group] = field(default_factory=list)
    not_sorted: dict[str, str] = field(default_factory=dict)
    suggestions: list[Group] = field(default_factory=list)
    model_attempts: int = 0
    model_calls: int = 0
    model_cache_hits: int = 0
    fallback: str = ''
    partial: bool = False

    @property
    def grouped(self) -> int:
        return sum(len(group.chats) for group in self.groups)

    def validate(self, inventory: Inventory) -> None:
        ids = [chat for group in self.groups for chat in group.chats] + list(self.not_sorted)
        if len(ids) != len(set(ids)) or set(ids) != inventory.chats.keys():
            raise ValueError('Project composition does not account for every eligible chat exactly once.')


@dataclass(frozen=True)
class Folder:
    key: str
    name: str
    exists: bool
    generic: bool
    temporary: bool = False


class Folders:
    def __init__(self, home: Path | None = None):
        self.filters = FolderFilters(home=home)
        self.describe = lru_cache(maxsize=8192)(self._describe)

    def _describe(self, path: str) -> Folder:
        folder = Path(path)
        if (not path or '\x00' in path or has_network_or_device_prefix(path)
                or not folder.is_absolute()):
            return Folder('', folder.name, False, True)
        key = folder_key(path)
        excluded = self.filters.excluded_reason(path, key)
        generic = (key == self.filters.home or folder.parent == folder or excluded is not None
                   or _is_chat_folder(path))
        return Folder(key, folder.name, folder.is_dir(), generic, excluded == 'temp')


def chat_folder(chat: Chat, *, blind: bool) -> str:
    # Claude can switch cwd mid-turn. Its original workspace is the durable
    # folder fact. Codex has a separate record when a chat is actually moved.
    return (chat.recorded_folder if not blind else '') or chat.card.started or chat.card.last_folder


def group_by_facts(inventory: Inventory, apps: AppProjects | None = None, *,
                   blind: bool = False, folders: Folders | None = None) -> Composition:
    folders = folders or Folders()
    result = Composition()
    apps = AppProjects() if blind or apps is None else apps
    projects = {p.project_id: p for p in apps.local if p.project_id}
    project_paths: dict[str, set[str]] = {}
    for project in projects.values():
        folder = folders.describe(project.path)
        if folder.key and not folder.generic:
            project_paths.setdefault(folder.key, set()).add(project.project_id)

    buckets: dict[tuple[str, str], list[Chat]] = {}
    for chat in sorted(inventory.chats.values(), key=lambda item: item.id):
        folder = folders.describe(chat_folder(chat, blind=blind))
        assigned = apps.assignments.get(chat.id.removeprefix('codex:')) if chat.engine == 'codex' else None
        if assigned in projects:
            key = ('recorded', str(assigned))
        elif len(matches := project_paths.get(folder.key, set())) == 1:
            key = ('recorded', next(iter(matches)))
        elif chat.error:
            result.not_sorted[chat.id] = chat.error
            continue
        elif folder.generic and not chat.card.first:
            result.not_sorted[chat.id] = 'no_user_excerpt'
            continue
        elif folder.temporary:
            result.not_sorted[chat.id] = 'temp_folder'
            continue
        elif folder.generic:
            result.not_sorted[chat.id] = 'shared_or_unassigned_folder'
            continue
        else:
            key = ('folder', folder.key)
        buckets.setdefault(key, []).append(chat)

    for (reason, key), chats in buckets.items():
        latest = max(chats, key=lambda chat: chat.card.last_date)
        folder = folders.describe(chat_folder(latest, blind=blind))
        name = projects[key].name if reason == 'recorded' else folder.name
        result.groups.append(Group(tuple(chat.id for chat in chats), excerpt(name, 120) or 'Project',
                                   latest.card.title, reason))
    result.validate(inventory)
    return result
