"""Keep native page fullscreen within the dashboard's viewport."""
from __future__ import annotations

from typing import Any, Callable

from mc.browser_route_access import active_human_tab
from mc.browser_stream import bump

_WORLD = 'clayrune-browser-fullscreen'
_BINDING = 'clayruneFullscreenChanged'
_OBSERVER = """
if (window === top) {
    document.addEventListener('fullscreenchange', event => {
        if (event.isTrusted) globalThis.clayruneFullscreenChanged(document.fullscreenElement ? 'on' : 'off');
    });
}
"""


def keep_window_bounds(pane: dict, target: str, view: tuple[int, ...]) -> bool:
    # A dashboard refocus can resend the same view while native fullscreen
    # is entering. Fitting that window normally would immediately exit it.
    return bool(active_human_tab(pane, target) and pane.get('fullscreen_view', view) == view)


class Fullscreen:
    def __init__(self, pane: dict, send: Callable[..., int], target_for_sid: Callable):
        self.pane = pane
        self.send = send
        self.target_for_sid = target_for_sid
        self.overrides: dict[str, str | None] = {}

    def install(self, sid: str | None = None) -> None:
        self._send('Runtime.addBinding', {'name': _BINDING, 'executionContextName': _WORLD}, sid)
        self._send('Page.addScriptToEvaluateOnNewDocument',
                   {'source': _OBSERVER, 'worldName': _WORLD, 'runImmediately': True}, sid)

    def _send(self, method: str, params: dict, sid: str | None) -> bool:
        try:
            self.send(method, params, session_id=sid)
        except Exception as exc:
            print(f'[browser] fullscreen command failed: {method}: {type(exc).__name__}', flush=True)
            return False
        return True

    def _entered(self, target: str, sid: str | None) -> None:
        if not active_human_tab(self.pane, target):
            return
        # Mobile tabs already have this viewport override. A desktop
        # fullscreen window expands to the headless display's work area.
        # Override just this target's renderer and screencast.
        if self.pane.get('device_mode') == 'desktop' and (view := self.pane.get('view')):
            width, height = view
            if self._send('Emulation.setDeviceMetricsOverride', {
                'width': width, 'height': height, 'screenWidth': width, 'screenHeight': height,
                'deviceScaleFactor': self.pane.get('dpr', 1), 'mobile': False,
            }, sid):
                self.overrides[target] = sid
        self.pane['fullscreen'] = {'target_id': target}
        self.pane['fullscreen_view'] = self.pane.get('view')
        bump(self.pane, 'fullscreen_seq')

    def _exited(self, target: str, *, detached: bool = False) -> None:
        if target in self.overrides:
            sid = self.overrides.pop(target)
            if not detached and self.pane.get('device_mode') != 'mobile':
                if self._send('Emulation.clearDeviceMetricsOverride', {}, sid) and (view := self.pane.get('view')):
                    # Chromium restores its window bounds on exit, but clearing
                    # metrics restores the old fullscreen compositor size.
                    self._send('Emulation.setVisibleSize', {'width': view[0], 'height': view[1]}, sid)
        if (self.pane.get('fullscreen') or {}).get('target_id') == target:
            self.pane['fullscreen'] = None
            self.pane.pop('fullscreen_view', None)
            bump(self.pane, 'fullscreen_seq')

    def event(self, msg: dict[str, Any]) -> bool:
        method = msg.get('method')
        params = msg.get('params') or {}
        sid = msg.get('sessionId')
        if method == 'Runtime.bindingCalled' and params.get('name') == _BINDING:
            if target := self.target_for_sid(self.pane, sid):
                if params.get('payload') == 'on':
                    self._entered(target, sid)
                elif params.get('payload') == 'off':
                    self._exited(target)
            return True
        if method == 'Page.frameNavigated' and not (params.get('frame') or {}).get('parentId'):
            if target := self.target_for_sid(self.pane, sid):
                self._exited(target)
        elif method in ('Target.targetDestroyed', 'Target.detachedFromTarget'):
            target = params.get('targetId') or self.target_for_sid(self.pane, params.get('sessionId'))
            if target:
                self._exited(target, detached=True)
        return False
