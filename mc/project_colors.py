"""Persist a project color when a record first needs one."""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from threading import Lock
from typing import Any

from mc.project_mutate import Unchanged, mutate_project

# Keep the order in sync with the automatic choices in project-chat-identity.js.
# The first color with the lowest count wins ties.
_PALETTE = (
    ('project-orange', 'project-orange-dim'),
    ('green-text', 'green-dim'),
    ('purple-text', 'purple-dim'),
    ('project-teal', 'project-teal-dim'),
    ('amber-text', 'amber-dim'),
    ('project-magenta', 'project-magenta-dim'),
    ('project-olive', 'project-olive-dim'),
    ('project-cyan', 'project-cyan-dim'),
    ('project-indigo', 'project-indigo-dim'),
    ('project-copper', 'project-copper-dim'),
    ('project-plum', 'project-plum-dim'),
    ('project-lime', 'project-lime-dim'),
    ('text-dim', 'surface3'),
)
_RESERVED = {'_ideas', '_incognito'}
_creation_lock = Lock()


def _color(project: dict[str, Any]) -> str:
    choice = project.get('modal_color')
    color = choice.get('color') if isinstance(choice, dict) else None
    return color if isinstance(color, str) else ''


def _usage(projects: Iterable[dict[str, Any]]) -> Counter[str]:
    return Counter(_color(project) for project in projects if project.get('id') not in _RESERVED)


def _assign(project: dict[str, Any], usage: Counter[str]) -> str:
    color, bg = min(_PALETTE, key=lambda pair: usage[f'var(--{pair[0]})'])
    value = f'var(--{color})'
    prior = project.get('modal_color')
    choice = prior.copy() if isinstance(prior, dict) else {}
    choice.update(color=value, bg=f'var(--{bg})')
    project['modal_color'] = choice
    return value


@contextmanager
def on_create(
    project_id: str, project: Any, *, is_new: bool, load_projects: Callable[[], list[dict]],
) -> Iterator[None]:
    # The caller holds the record lock. Serialize new automatic assignments
    # through the actual write so concurrent creators see each other's picks.
    if not is_new or project_id in _RESERVED or not isinstance(project, dict) or _color(project):
        yield
        return
    with _creation_lock:
        _assign(project, _usage(load_projects()))
        yield


def backfill(load_projects: Callable[[], list[dict]]) -> None:
    """Run before serving requests. Re-read each candidate under its record lock."""
    projects = load_projects()
    usage = _usage(projects)

    def assign_if_missing(project: dict) -> str | Unchanged:
        color = _color(project)
        return Unchanged(color) if color else _assign(project, usage)

    for snapshot in sorted(projects, key=lambda project: str(project.get('id', ''))):
        pid = snapshot.get('id')
        if isinstance(pid, str) and pid and pid not in _RESERVED and not _color(snapshot):
            color = mutate_project(pid, assign_if_missing)
            if color:
                usage[color] += 1
