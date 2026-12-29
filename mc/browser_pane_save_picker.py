"""Report a native File System Access picker that Chromium already canceled."""
from time import monotonic

from mc.browser_route_access import active_human_tab
from mc.browser_stream import bump

_NOTICE_INTERVAL = 5


def take_node_less_chooser(pane: dict, target: str | None, params: dict) -> bool:
    """Legacy CDP chooser events carry a node only for HTML file inputs."""
    if params.get('backendNodeId') is not None:
        return False
    now = monotonic()
    if active_human_tab(pane, target) and now >= pane.get('save_picker_next_notice', 0):
        pane['save_picker_next_notice'] = now + _NOTICE_INTERVAL
        pane['save_picker_notice'] = {'target_id': target, 'id': pane.get('save_picker_notice_seq', 0) + 1}
        bump(pane, 'save_picker_notice_seq')
    return True
