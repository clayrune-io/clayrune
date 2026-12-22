"""Pinch zoom and viewport reconciliation on the pane's CDP reader."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from time import monotonic
from typing import Any, Callable

from mc.browser_route_access import is_chat_grant_target


@dataclass(frozen=True)
class _Target:
    id: str | None
    cdp_session: str | None
    unresolved: bool


@dataclass
class _Prediction:
    viewport: tuple[float, float, float]
    at: float
    probing: bool = False
    last: tuple[float, float, float] | None = None
    tries: int = 0


class Zoom:
    """Keep each pinch and its metrics replies on one tab and caller class."""

    def __init__(self, pane: dict[str, Any], default_view: tuple[int, int]):
        self.pane = pane
        self.default_view = default_view
        self.target: _Target | None = None
        self.prediction: _Prediction | None = None
        self.pending: dict[str, Any] | None = None
        self.metrics_id: int | None = None
        self.probed: _Prediction | None = None

    def _current(self, target: _Target, sid: str | None) -> bool:
        return (target.id == self.pane.get('active_target_id') and target.cdp_session == sid
                and not (target.unresolved and is_chat_grant_target(self.pane, target.id)))

    def request(self, data: dict[str, Any], send: Callable[..., int], sid: str | None) -> None:
        target = _Target(data['target_id'], sid, data['unresolved'])
        if not self._current(target, sid):
            return
        if target != self.target:
            self.target = target
            self.prediction = self.probed = None
            self.metrics_id = None
        pred = self.prediction
        if pred is not None and monotonic() - pred.at <= 0.6:
            self._apply(data, pred.viewport, send, sid)
        else:
            # Scale is absolute, so the newest step supersedes earlier pending input.
            self.pending = data
            if self.metrics_id is None:
                self.metrics_id = send('Page.getLayoutMetrics', {}, session_id=sid)

    def settle(self, frame: dict[str, Any], sid: str | None) -> None:
        pred = self.prediction
        if pred is None or pred.probing or self.target is None:
            return
        if not self._current(self.target, sid):
            return
        if abs(frame['pageScaleFactor'] - pred.viewport[0]) >= 0.02:
            if monotonic() - pred.at > 0.6:
                self.prediction = None
            return
        pred.probing = True
        self.pane['cmd_queue'].put(('_zoom_probe', {'prediction': pred}))

    def probe(self, pred: _Prediction, send: Callable[..., int], sid: str | None) -> None:
        if (pred is self.prediction and self.metrics_id is None and self.target is not None
                and self._current(self.target, sid)):
            self.metrics_id = send('Page.getLayoutMetrics', {}, session_id=sid)
            self.probed = pred

    def answer(self, msg: dict[str, Any], send: Callable[..., int], sid: str | None) -> None:
        self.metrics_id = None
        pending, self.pending = self.pending, None
        probed, self.probed = self.probed, None
        if self.target is None or not self._current(self.target, sid) or 'error' in msg:
            return
        viewport = (msg.get('result') or {}).get('cssVisualViewport') or {}
        real = (float(viewport.get('scale') or 1.0), float(viewport.get('pageX') or 0),
                float(viewport.get('pageY') or 0))
        if pending is not None:
            self._apply(pending, real, send, sid)
        elif probed is not None and probed is self.prediction:
            self._reconcile(probed, real, send, sid)

    def _apply(self, data, base, send, sid):
        # Chromium scales about the top left. Pan in page pixels to keep the
        # page point under the pinch still, then reconcile against the next frame.
        scale = max(0.25, min(5.0, float(data['scale'])))
        old_scale, old_x, old_y = base
        x, y = float(data['x']), float(data['y'])
        new_x = max(0.0, old_x + x / old_scale - x / scale)
        new_y = max(0.0, old_y + y / old_scale - y / scale)
        self.prediction = _Prediction((scale, new_x, new_y), monotonic())
        send('Emulation.setPageScaleFactor', {'pageScaleFactor': scale}, session_id=sid)
        dx, dy = new_x - old_x, new_y - old_y
        if abs(dx) >= 0.5 or abs(dy) >= 0.5:
            self._pan(dx, dy, scale, send, sid)

    def _reconcile(self, pred, real, send, sid):
        scale, x, y = pred.viewport
        if abs(real[0] - scale) >= 0.02:
            self.prediction = None
            return
        # Wheel panning animates. Correcting it mid-flight overshoots, so wait
        # until two readings agree and bound retries if the page keeps moving.
        last, pred.last = pred.last, real
        if last is None or abs(last[1] - real[1]) > 0.5 or abs(last[2] - real[2]) > 0.5:
            pred.tries += 1
            if pred.tries < 10:
                timer = threading.Timer(0.1, self.pane['cmd_queue'].put,
                                        [('_zoom_probe', {'prediction': pred})])
                timer.daemon = True
                timer.start()
                return
        self.prediction = None
        dx, dy = x - real[1], y - real[2]
        if abs(dx) >= 1.5 or abs(dy) >= 1.5:
            self._pan(dx, dy, real[0], send, sid)

    def _pan(self, dx, dy, scale, send, sid):
        width = self.pane.get('frame_w') or self.default_view[0]
        height = self.pane.get('frame_h') or self.default_view[1]
        send('Input.dispatchMouseEvent', {'type': 'mouseWheel', 'x': width / 2 / scale,
                                         'y': height / 2 / scale, 'deltaX': dx, 'deltaY': dy},
             session_id=sid)
