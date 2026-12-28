"""Retire a project's chat writers and remove its files as one operation."""

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

from mc import agent_log_file
from mc.core import _log
from mc.project_record_path import project_record_path

_RETIRED = '_project_deleted'


def retired(session: Mapping[str, Any]) -> bool:
    return bool(session.get(_RETIRED))


def write_log(session: Mapping[str, Any], path: Path, update: Callable, mutate: Callable):
    """Recheck under the same lock as deletion, just before writing the log."""
    with agent_log_file.process_lock(path):
        if retired(session):
            return False
        return update(session['project_id'], mutate)


def canonical_id(record: Path) -> str:
    """Use the filename's actual case for the project's durable revocations."""
    for candidate in record.parent.iterdir():
        if candidate.name == record.name:
            return record.stem
        if candidate.name.casefold() == record.name.casefold() and belongs_to(record, candidate.stem):
            return candidate.stem
    return record.stem


def belongs_to(record: Path, project_id: str) -> bool:
    if project_id == record.stem:
        return True
    if project_id.casefold() != record.stem.casefold():
        return False
    candidate = project_record_path(record.parent, project_id)
    try:
        return candidate is not None and candidate.samefile(record)
    except FileNotFoundError:
        return False


def delete_files(record: Path, log: Path, attachments: Iterable[Path],
                 revoke: Callable[[], None], sessions: Iterable[dict]) -> None:
    """Stage same-directory renames, rolling them back on any refusal.

    Stage the record last, so an I/O refusal leaves the project discoverable.
    Retire the readers before releasing their write lock, including the readers
    which already finished processing stdout and are waiting to save.
    """
    tag = uuid4().hex
    staged: list[tuple[Path, Path]] = []
    with agent_log_file.transaction(log, create=False):
        try:
            for path in (log, *attachments, record):
                target = path.with_name(f'.delete-{tag}-{path.name}.pending')
                try:
                    path.replace(target)
                except FileNotFoundError:
                    if path == record:
                        raise
                else:
                    staged.append((path, target))
            revoke()
        except BaseException:
            for path, target in reversed(staged):
                try:
                    target.replace(path)
                except OSError as exc:
                    _log(f'[project-delete] could not restore {path} from {target}: {exc}')
            raise
        for session in sessions:
            session[_RETIRED] = True

    # The logical removal is committed. An unlink failure leaves a recoverable
    # file outside the active record names and is recorded for the operator.
    for _, target in staged:
        try:
            target.unlink()
        except OSError as exc:
            _log(f'[project-delete] could not remove staged file {target}: {exc}')
