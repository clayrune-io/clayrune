"""One notice per condition, taken down when the condition ends.

The health checks (mc/schedule_alarm.py, mc/unpushed_alarm.py) poll, so this
is what keeps a standing problem from notifying on every poll: a condition has
a key; raising a key that is already up does nothing; clearing removes its
Inbox row. Delivery is the existing Inbox + push path (push_mobile), no other
channel. State is one JSON file beside, never inside, ``data/projects/``.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from mc.atomic_json import write_json_atomic
from mc.core import _log, now_iso

FILENAME = 'health_alarms.json'

_lock = threading.RLock()
_path: Path | None = None
_push = None     # the push_mobile module (or a test double)
_wants_push = None


def wire(state_path, push, wants_push=None) -> None:
    global _path, _push, _wants_push
    _path = Path(state_path)
    _push = push
    _wants_push = wants_push


def _load() -> dict:
    data: dict = {}
    try:
        data = json.loads(_path.read_text(encoding='utf-8'))  # type: ignore[union-attr]
    except FileNotFoundError:
        pass
    except Exception as e:
        _log(f'[health] alarm state unreadable ({e}); starting empty')
    if not isinstance(data, dict):
        data = {}
    data.setdefault('notices', {})
    data.setdefault('data', {})
    return data


def _save(state: dict) -> None:
    write_json_atomic(_path, state, indent=2, ensure_ascii=False)  # type: ignore[arg-type]


def _url(key: str, project_id: str) -> str:
    return (f'/?project={project_id}&alarm={key}' if project_id else f'/?alarm={key}')


def raise_notice(key: str, title: str, body: str, *, project_id: str = '',
                 url: str = '', alarm: bool = True) -> bool:
    """Put the notice up unless it already is. True only when newly raised.

    Recorded only after the Inbox row is saved, so a failed delivery is tried
    again on the next poll instead of being marked as told.

    ``url`` is where a tap leads (default: the project). ``alarm=False`` marks a
    notice that is not a health problem, so ``active()`` leaves it out.
    """
    if _path is None or _push is None:
        return False
    with _lock:
        state = _load()
        if key in state['notices']:
            return False
        url = url or _url(key, project_id)
        if not _push._append_notification(title=title, body=body, url=url, kind='agent',
                                          project_id=project_id, session_id=''):
            _log(f'[health] could not record notice {key}; will retry')
            return False
        state['notices'][key] = {'title': title, 'body': body, 'since': now_iso(),
                                 'project_id': project_id, 'url': url}
        if not alarm:
            state['notices'][key]['alarm'] = False
        _save(state)
    _log(f'[health] {title}: {body}')
    try:
        if _wants_push is None or _wants_push(project_id):
            _push._notify_push(title, body, url=url, project_id=project_id,
                               kind='agent', log_inbox=False)
    except Exception as e:
        _log(f'[health] push for {key} failed: {e}')
    return True


def clear(key: str) -> bool:
    """Take the notice down. True when there was one."""
    if _path is None or _push is None:
        return False
    with _lock:
        state = _load()
        row = state['notices'].pop(key, None)
        if row is None:
            return False
        try:
            with _push._notif_lock:
                items = _push._load_notifications()
                kept = [n for n in items if n.get('url') != row.get('url')]
                if len(kept) != len(items):
                    _push._save_notifications(kept)
        except Exception as e:
            _log(f'[health] could not remove the Inbox row for {key}: {e}')
        _save(state)
    _log(f'[health] cleared: {key}')
    return True


def keys(prefix: str = '') -> list:
    if _path is None:
        return []
    with _lock:
        return [k for k in _load()['notices'] if k.startswith(prefix)]


def active() -> list:
    """The health alarms that are up, for the status route. Never raises."""
    if _path is None:
        return []
    try:
        with _lock:
            rows = _load()['notices']
        return [{'key': k, 'title': v.get('title'), 'body': v.get('body'),
                 'since': v.get('since'), 'project_id': v.get('project_id', '')}
                for k, v in rows.items() if v.get('alarm', True)]
    except Exception as e:
        _log(f'[health] could not list alarms: {e}')
        return []


def get_data(name: str) -> dict:
    if _path is None:
        return {}
    with _lock:
        return _load()['data'].get(name, {})


def set_data(name: str, value: dict) -> None:
    if _path is None:
        return
    with _lock:
        state = _load()
        if state['data'].get(name, {}) == value:
            return
        state['data'][name] = value
        _save(state)
