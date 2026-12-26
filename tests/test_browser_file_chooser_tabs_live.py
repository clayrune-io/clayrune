"""An upload link must open the pane's own picker in every tab, not only the first (real Chromium).

`Page.setInterceptFileChooserDialog` is per target. It was sent for the root tab alone, so an upload
link in any other tab did nothing: headless Chromium shows no picker and the pane was never told."""
import http.server
import io
import threading

import pytest

from tests.test_browser_cdp_pipe_live import HUMAN, _wait, pane  # noqa: F401  (fixture used by name)

HOME = ('<!doctype html><title>Home</title><body style="margin:0"><a href="/upload" target="_blank" '
        'style="position:absolute;left:10px;top:10px;width:200px;height:50px;background:#cde">open</a>'
        '<script>onload=()=>fetch("/home-ready")</script></body>')
UPLOAD = ('<!doctype html><title>Upload</title><body style="margin:0"><input id="f" type="file" style="display:none">'
          '<button style="position:absolute;left:10px;top:10px;width:200px;height:50px" onclick="f.click()">Upload a photo</button>'
          '<script>f.onchange=()=>fetch("/got?"+f.files[0].name+"="+f.files[0].size);onload=()=>fetch("/upload-ready")</script></body>')


@pytest.fixture
def site():
    # The pages report to this server, so the test never has to guess which tab an evaluate would hit.
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write({'/': HOME, '/upload': UPLOAD}.get(self.path, '').encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_port}', seen
    srv.shutdown()


def _click(client, s):
    r = client.post('/api/browser/input', headers=HUMAN,
                    json={'session_id': s['session_id'], 'type': 'mouse', 'x': 60, 'y': 30})
    assert r.status_code == 200, r.get_data(as_text=True)


@pytest.mark.parametrize('second_tab', [False, True], ids=['first-tab', 'second-tab'])
def test_upload_link_opens_the_pane_picker_and_takes_the_file(pane, site, monkeypatch, tmp_path, second_tab):  # noqa: F811
    from mc.blueprints import browser_routes as br
    monkeypatch.setattr(br, '_UPLOADS_DIR', tmp_path)
    client, launch = pane
    base, seen = site
    s = launch(base + ('/' if second_tab else '/upload'), ephemeral=True)
    if second_tab:
        _wait(lambda: '/home-ready' in seen, what='home page')
        _click(client, s)
    _wait(lambda: '/upload-ready' in seen, what='upload page')
    if second_tab:
        _wait(lambda: s.get('active_target_id') not in (None, s['root_target_id']), what='second tab in front')

    _click(client, s)
    _wait(lambda: s.get('file_chooser'), what='pane file picker')
    r = client.post('/api/browser/file-chooser', headers=HUMAN, content_type='multipart/form-data',
                    data={'session_id': s['session_id'], 'file': (io.BytesIO(b'picture'), 'me.jpg')})
    assert r.status_code == 200, r.get_data(as_text=True)
    _wait(lambda: any(p.startswith('/got?') and p.endswith('=7') for p in seen), what='file on the page')
