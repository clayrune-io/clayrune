"""The dashboard address for Chromium's top-level error document."""
from typing import Any

_ERROR_URL = 'chrome-error://chromewebdata/'


def observe(tab: dict[str, Any], frame: dict[str, Any]) -> None:
    unreachable = frame.get('unreachableUrl')
    if frame.get('url') == _ERROR_URL and isinstance(unreachable, str) and unreachable:
        tab['failed_address'] = unreachable
    else:
        tab.pop('failed_address', None)


def stream_fields(pane: dict[str, Any]) -> dict[str, str]:
    tab = (pane.get('tabs') or {}).get(pane.get('active_target_id')) or {}
    failed = tab.get('failed_address')
    return {'display_url': failed} if failed and pane.get('live_url') == _ERROR_URL else {}
