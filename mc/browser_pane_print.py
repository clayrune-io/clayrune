"""Render a dashboard tab to PDF and deliver it through pane downloads."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from flask import jsonify, request

from mc import state
from mc.browser_route_access import dashboard_only, refuse_unresolved_dashboard
from mc.browser_stream import bump

_WORLD = 'clayrune-browser-print'
_BINDING = 'clayrunePrintRequested'
_COMMAND = '_print_pdf'
_SOURCE = """
if (window === top) {
    window.addEventListener('beforeprint', event => {
        if (event.isTrusted) globalThis.clayrunePrintRequested('');
    });
}
"""
_TIMEOUT = 30
_INPUT_WINDOW = 1.0
_CHUNK_SIZE = 256 * 1024


def _human_tab(pane: dict, target: str | None) -> dict | None:
    tab = (pane.get('tabs') or {}).get(target)
    if (not tab or pane.get('active_target_id') != target or tab.get('agent_control')
            or target in pane.get('chat_grant_targets', ())
            or (pane.get('page_disposition') or {}).get(target) in ('agent-control', 'agent-popup', 'hidden')):
        return None
    return tab


def _printable(tab: dict) -> bool:
    return (tab.get('url') or '').startswith(('http://', 'https://'))


def register_routes(bp):
    @bp.post('/api/browser/print')
    @dashboard_only('print a page from the browser dashboard')
    def print_page():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('session_id'), str):
            return jsonify(error='invalid_session'), 400
        pane = state.browser_sessions.get(data['session_id'])
        if not pane or pane['status'] != 'running':
            return jsonify(error='unknown_session'), 404
        target = data.get('target_id')
        if not isinstance(target, str):
            return jsonify(error='invalid_target'), 400
        if refused := refuse_unresolved_dashboard(pane, target_id=target):
            return refused
        tab = _human_tab(pane, target)
        if not tab:
            return jsonify(error='tab_changed', message='Select a tab you control to print it.'), 409
        if not _printable(tab):
            return jsonify(error='page_unavailable', message='Open a web page to print it.'), 409
        if not pane.get('profile') or not pane.get('download_dir'):
            return jsonify(error='downloads_off', message='Open a saved profile to print to PDF.'), 403
        pane['cmd_queue'].put((_COMMAND, {'target_id': target, 'loader_id': tab.get('loader_id')}))
        return jsonify(ok=True), 202


@dataclass
class Job:
    target: str
    loader: str | None
    sid: str | None
    entry: dict
    deadline: float
    waiting: int = 0
    stream: str | None = None
    path: Path | None = None


class Print:
    def __init__(self, pane: dict, send: Callable[..., int], target_for_sid: Callable,
                 finalize: Callable, max_bytes: int):
        self.pane = pane
        self.send = send
        self.target_for_sid = target_for_sid
        self.finalize = finalize
        self.max_bytes = max_bytes
        self.job: Job | None = None
        self.abandoned: dict[int, str | None] = {}
        self.input_for: tuple[str, str | None, float] | None = None

    def install(self, sid: str | None = None) -> None:
        try:
            self.send('Runtime.enable', {}, session_id=sid)
            self.send('Runtime.addBinding', {'name': _BINDING, 'executionContextName': _WORLD}, session_id=sid)
            self.send('Page.addScriptToEvaluateOnNewDocument',
                      {'source': _SOURCE, 'worldName': _WORLD, 'runImmediately': True}, session_id=sid)
        except Exception as exc:
            print(f'[browser] print observer setup failed: {type(exc).__name__}', flush=True)

    def note_input(self, method: str, params: dict) -> None:
        click = (method == 'Input.dispatchMouseEvent' and params.get('type') in ('mousePressed', 'mouseReleased')
                 and params.get('button') == 'left')
        key = method == 'Input.dispatchKeyEvent' and params.get('key') in ('Enter', ' ')
        if not (click or key) or self.job:
            return
        target = self.pane.get('active_target_id')
        if isinstance(target, str) and (tab := _human_tab(self.pane, target)):
            self.input_for = target, tab.get('loader_id'), monotonic() + _INPUT_WINDOW

    def requested(self, method: str, params: dict) -> bool:
        if method != _COMMAND:
            return False
        tab = _human_tab(self.pane, params['target_id'])
        if tab and tab.get('loader_id') == params['loader_id']:
            self.start(params['target_id'])
        return True

    def start(self, target: str) -> None:
        tab = _human_tab(self.pane, target)
        profile_dir = self.pane.get('download_dir')
        if self.job or not tab or not self.pane.get('profile') or not profile_dir:
            return
        if not _printable(tab):
            return
        self.input_for = None
        guid = uuid4().hex
        entry = {'guid': guid, 'filename': 'Printed-page.pdf', 'state': 'in_progress', 'printed': True,
                 'received_bytes': 0, 'total_bytes': 0}
        job = Job(target, tab.get('loader_id'), tab.get('session_id'), entry, monotonic() + _TIMEOUT)
        self.job = job
        self.pane.setdefault('downloads', {})[guid] = entry
        bump(self.pane, 'downloads_seq')
        try:
            path = Path(profile_dir) / guid
            with path.open('xb'):
                pass
            job.path = path
            job.waiting = self.send('Page.printToPDF',
                                    {'transferMode': 'ReturnAsStream', 'printBackground': True,
                                     'preferCSSPageSize': True}, session_id=job.sid)
        except Exception as exc:
            self._failed(exc)

    def event(self, msg: dict[str, Any]) -> bool:
        params = msg.get('params') or {}
        if msg.get('method') == 'Runtime.bindingCalled' and params.get('name') == _BINDING:
            arm = self.input_for
            if arm and self.target_for_sid(self.pane, msg.get('sessionId')) == arm[0]:
                tab = _human_tab(self.pane, arm[0])
                self.input_for = None
                if tab and tab.get('loader_id') == arm[1] and monotonic() <= arm[2]:
                    self.start(arm[0])
            return True
        command_id = msg.get('id')
        if command_id is not None and command_id in self.abandoned:
            sid = self.abandoned.pop(command_id)
            if stream := (msg.get('result') or {}).get('stream'):
                self._close_stream(stream, sid)
            return True
        job = self.job
        if job is None or command_id != job.waiting:
            return False
        job.waiting = 0
        try:
            self._advance(job, msg)
        except Exception as exc:
            self._failed(exc)
        return True

    def _advance(self, job: Job, msg: dict) -> None:
        if error := msg.get('error'):
            detail = error.get('message', '')
            if detail == 'Page is already being printed':
                self.close('The site’s print job is busy. Reload, then use Print to PDF in the pane.')
            else:
                self.close('Chromium could not print this page.')
            return
        result = msg.get('result') or {}
        tab = _human_tab(self.pane, job.target)
        if not tab or tab.get('loader_id') != job.loader:
            job.stream = job.stream or result.get('stream')
            self.close('The tab changed before the PDF was ready.')
            return
        if job.stream is None:
            job.stream = result.get('stream')
            if not job.stream:
                self.close('Chromium did not return a PDF.')
                return
        else:
            data = base64.b64decode(result['data'], validate=True)
            length = job.entry['received_bytes'] + len(data)
            if length > self.max_bytes or (not job.entry['received_bytes'] and not data.startswith(b'%PDF-')):
                self.close('The PDF was invalid or exceeded the download limit.')
                return
            assert job.path is not None
            with job.path.open('ab') as output:
                output.write(data)
            job.entry['received_bytes'] = length
            if result.get('eof'):
                self.finalize(self.pane, job.entry)
                if job.entry.get('serve_url'):
                    job.entry.update(state='completed', total_bytes=length)
                    self.close()
                else:
                    self.close('The PDF could not be saved.')
                return
        job.waiting = self.send('IO.read', {'handle': job.stream, 'size': _CHUNK_SIZE}, session_id=job.sid)

    def expire(self) -> None:
        job = self.job
        if job is None:
            return
        tab = _human_tab(self.pane, job.target)
        if not tab or tab.get('loader_id') != job.loader:
            self.close('The tab changed before the PDF was ready.')
        elif monotonic() >= job.deadline:
            self.close('Printing the page timed out.')

    def _failed(self, exc: Exception) -> None:
        print(f'[browser] PDF download failed: {type(exc).__name__}', flush=True)
        self.close('The PDF could not be saved.')

    def close(self, error: str | None = None) -> None:
        job, self.job = self.job, None
        if job is None:
            return
        if job.stream:
            self._close_stream(job.stream, job.sid)
        elif job.waiting:
            # The PDF command can answer after navigation canceled its job.
            self.abandoned[job.waiting] = job.sid
        if job.path is not None:
            try:
                job.path.unlink(missing_ok=True)
            except OSError as exc:
                print(f'[browser] PDF file cleanup failed: {type(exc).__name__}', flush=True)
        if job.entry['state'] != 'completed':
            job.entry.update(state='canceled', error=error or 'Printing stopped.')
        bump(self.pane, 'downloads_seq')

    def _close_stream(self, handle: str, sid: str | None) -> None:
        try:
            self.send('IO.close', {'handle': handle}, session_id=sid)
        except Exception as exc:
            print(f'[browser] PDF stream cleanup failed: {type(exc).__name__}', flush=True)
