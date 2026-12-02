"""Installation-wide gate for unattended browser operation."""

from mc import state

CONFIG_KEY = 'browser_unattended_operate_enabled'


def enabled() -> bool:
    return state.CONFIG.get(CONFIG_KEY) is True
