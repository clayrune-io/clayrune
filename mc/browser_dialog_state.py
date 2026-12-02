"""Keep each Chromium dialog with the tab that produced it."""
from typing import Any


def visible(session: dict[str, Any]) -> dict[str, Any] | None:
    return session.get('dialogs_by_target', {}).get(session.get('active_target_id'))


def update(session: dict[str, Any], target: str | None, dialog: dict[str, Any] | None) -> None:
    if target is None:
        return
    dialogs = session.setdefault('dialogs_by_target', {})
    if dialog is None:
        dialogs.pop(target, None)
    else:
        dialogs[target] = {'target_id': target, **dialog}
    publish(session)


def publish(session: dict[str, Any]) -> None:
    dialog = visible(session)
    if session.get('dialog') != dialog:
        session['dialog'] = dialog
        session['dialogs_seq'] = session.get('dialogs_seq', 0) + 1
