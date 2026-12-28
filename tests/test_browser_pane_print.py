from queue import Queue
from unittest.mock import Mock

from flask import Flask
import pytest

from mc import browser_pane_print, caller_attribution, state
from mc.blueprints import browser_routes


@pytest.mark.parametrize(('pane_changes', 'tab_changes', 'status', 'error'), [
    ({'profile': None}, {}, 403, 'downloads_off'),
    ({'download_dir': None}, {}, 403, 'downloads_off'),
    ({}, {'agent_control': True}, 409, 'tab_changed'),
    ({'chat_grant_targets': {'page'}}, {}, 409, 'tab_changed'),
    ({'page_disposition': {'page': 'agent-popup'}}, {}, 409, 'tab_changed'),
    ({'page_disposition': {'page': 'hidden'}}, {}, 409, 'tab_changed'),
    ({}, {'url': 'chrome-error://chromewebdata/'}, 409, 'page_unavailable'),
    ({}, {}, 202, None),
])
def test_print_obeys_tab_and_download_gates(monkeypatch, tmp_path, pane_changes, tab_changes,
                                           status, error):
    monkeypatch.setattr(caller_attribution, 'request_attribution', lambda *a, **k:
                        caller_attribution.Attribution(caller_attribution.UNATTRIBUTED, None, None, 'test'))
    queued = Queue()
    tab = {'url': 'https://example.org/', 'loader_id': 'document', **tab_changes}
    pane = {'status': 'running', 'tabs': {'page': tab}, 'active_target_id': 'page',
            'cmd_queue': queued, 'profile': 'saved', 'download_dir': str(tmp_path), **pane_changes}
    monkeypatch.setitem(state.browser_sessions, 'print-test', pane)
    app = Flask(__name__)
    app.register_blueprint(browser_routes.bp)
    result = app.test_client().post('/api/browser/print', json={'session_id': 'print-test', 'target_id': 'page'})
    assert result.status_code == status
    assert result.json.get('error') == error
    if status == 202:
        assert queued.get_nowait() == ('_print_pdf', {'target_id': 'page', 'loader_id': 'document'})
    assert queued.empty()


def test_navigation_closes_a_pdf_stream_that_arrives_after_canceling(tmp_path):
    tab = {'url': 'https://example.org/', 'loader_id': 'original', 'session_id': 'cdp-page'}
    pane = {'active_target_id': 'page', 'tabs': {'page': tab}, 'profile': 'saved', 'download_dir': str(tmp_path)}
    send = Mock(side_effect=[42, 43])
    printer = browser_pane_print.Print(pane, send, Mock(), Mock(), 1024)
    printer.start('page')
    tab['loader_id'] = 'replacement'
    printer.expire()
    assert not list(tmp_path.iterdir())
    assert printer.event({'id': 42, 'result': {'stream': 'late-pdf'}})
    send.assert_called_with('IO.close', {'handle': 'late-pdf'}, session_id='cdp-page')
