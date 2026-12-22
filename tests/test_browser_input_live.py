"""Browser-pane input path: request -> CDP translation, proven on a real page.

Written 2026-09-21 after an agent could not drive a signed-in pane: Ctrl+K and
Alt+ArrowDown never took effect and single `mouse` calls clicked nothing,
because the route dropped modifiers and treated a click as two requests.

The live tests launch their OWN headless Chromium (dedicated user-data-dir and
debugging port, killed by its own PID) against a page served from 127.0.0.1. Never a
third-party site: the point is to prove the input path, not to touch anyone's
account. Skipped when Chromium or websocket-client is unavailable.
"""
import http.server
import json
import threading
import subprocess
import tempfile
import time
import urllib.request

import pytest

from mc import browser_first_load
from mc.blueprints import browser_routes as br


# ---- pure translation -------------------------------------------------------

def test_combo_string_carries_the_modifier():
    down, up = br._input_commands({'type': 'key', 'key': 'Ctrl+K'})
    assert down[1]['modifiers'] == 2
    assert down[1]['key'] == 'k' and down[1]['code'] == 'KeyK'
    assert down[1]['windowsVirtualKeyCode'] == 75
    assert 'text' not in down[1]  # a shortcut must not also type a 'k'
    assert up[1]['type'] == 'keyUp' and up[1]['modifiers'] == 2


def test_alt_arrow_gets_keycode_and_modifier():
    down, _ = br._input_commands({'type': 'key', 'key': 'Alt+ArrowDown'})
    assert down[1]['modifiers'] == 1 and down[1]['windowsVirtualKeyCode'] == 40


def test_modifier_list_and_booleans_combine():
    down, _ = br._input_commands({'type': 'key', 'key': 'k',
                                  'modifiers': ['shift'], 'ctrl': True})
    assert down[1]['modifiers'] == 10


def test_pane_style_key_is_unchanged():
    # What static/js/browser-pane.js sends for a named key.
    down, up = br._input_commands({'type': 'key', 'key': 'Enter',
                                   'code': 'Enter', 'keyCode': 13})
    assert down[1]['windowsVirtualKeyCode'] == 13 and down[1]['modifiers'] == 0
    assert up[1]['type'] == 'keyUp'


def test_unknown_modifier_is_refused():
    with pytest.raises(ValueError):
        br._input_commands({'type': 'key', 'key': 'Hyper+K'})


def test_mouse_without_action_is_a_full_click():
    cmds = br._input_commands({'type': 'mouse', 'x': 10, 'y': 20})
    assert [c[1]['type'] for c in cmds] == ['mouseMoved', 'mousePressed', 'mouseReleased']
    assert cmds[1][1]['buttons'] == 1 and cmds[1][1]['button'] == 'left'


def test_pane_style_press_is_a_single_event():
    cmds = br._input_commands({'type': 'mouse', 'action': 'mousePressed',
                               'x': 1, 'y': 2, 'buttons': 1})
    assert len(cmds) == 1 and cmds[0][1]['type'] == 'mousePressed'


def test_unknown_type_is_refused():
    with pytest.raises(ValueError):
        br._input_commands({'type': 'teleport'})


def test_ime_update_sets_composition_not_a_commit():
    cmds = br._input_commands({'type': 'ime', 'phase': 'update', 'text': 'n'})
    assert cmds == [('Input.imeSetComposition',
                     {'text': 'n', 'selectionStart': 1, 'selectionEnd': 1})]


def test_ime_end_commits_via_insert_text():
    cmds = br._input_commands({'type': 'ime', 'phase': 'end', 'text': '你好'})
    assert cmds == [('Input.insertText', {'text': '你好'})]


def test_ime_end_with_no_text_is_a_no_op():
    # A composition the user cancelled (e.g. Escape) commits nothing — must not
    # insertText('') and clobber whatever the page already had.
    assert br._input_commands({'type': 'ime', 'phase': 'end', 'text': ''}) == []


def test_ime_unknown_phase_is_refused():
    with pytest.raises(ValueError):
        br._input_commands({'type': 'ime', 'phase': 'start', 'text': 'x'})


def test_edit_deletes_then_inserts_in_order():
    # Touch typing sends the diff of the pane's hidden input as ONE request:
    # N Backspaces first, then the replacement text.
    cmds = br._input_commands({'type': 'edit', 'delete': 2, 'text': 'the'})
    names = [c[0] for c in cmds]
    assert names == ['Input.dispatchKeyEvent'] * 4 + ['Input.insertText']
    downs = [c[1] for c in cmds if c[0] == 'Input.dispatchKeyEvent' and c[1]['type'] != 'keyUp']
    assert [d['key'] for d in downs] == ['Backspace', 'Backspace']
    assert cmds[-1] == ('Input.insertText', {'text': 'the'})


def test_edit_insert_only_and_delete_only():
    assert br._input_commands({'type': 'edit', 'text': 'r'}) == [('Input.insertText', {'text': 'r'})]
    assert len(br._input_commands({'type': 'edit', 'delete': 1})) == 2
    assert br._input_commands({'type': 'edit'}) == []


def test_edit_delete_count_is_capped():
    # A bad/hostile payload must not queue an unbounded number of CDP calls.
    assert len(br._input_commands({'type': 'edit', 'delete': 10 ** 6})) == 256 * 2


# ---- live: a real Chromium, a local page ------------------------------------

PAGE = """<!doctype html><html><body style="margin:0">
<a id="go" href="/landed" style="position:absolute;left:0;top:0;width:200px;height:100px;display:block">go</a>
<input id="f" type="file" style="position:absolute;left:0;top:120px">
<script>
window.log = [];
document.addEventListener('keydown', e => window.log.push(
  (e.ctrlKey ? 'Ctrl+' : '') + (e.altKey ? 'Alt+' : '') + e.key + ':' + e.keyCode));
window.mouseLog = [];
document.addEventListener('mousedown', e => window.mouseLog.push(
  {type: 'mousedown', button: e.button, buttons: e.buttons}));
document.addEventListener('contextmenu', e => window.mouseLog.push(
  {type: 'contextmenu', button: e.button}));
</script></body></html>"""


# A page with NO <meta name=viewport>: under mobile emulation Chromium lays it
# out 980px wide and zooms the picture out to fit (pageScaleFactor 412/980).
SCALE_PAGE = """<!doctype html><html><body style="margin:0">
<textarea id="q" style="position:absolute;left:500px;top:300px;width:300px;height:100px"></textarea>
<div id="s" style="position:absolute;left:100px;top:600px;width:300px;height:100px;overflow:auto"><div style="height:1000px"></div></div>
</body></html>"""


def load(call, url):
    """A Chromium that has just started can refuse its first page (mc/browser_first_load.py)."""
    browser_first_load.load(lambda: call('Page.navigate', {'url': url}).get('result'))


@pytest.fixture
def chromium():
    exe = br._find_chromium()
    ws_mod = br._import_ws()
    if not exe or ws_mod is None:
        pytest.skip('Chromium or websocket-client not available')
    port = br._free_port()
    udd = tempfile.mkdtemp(prefix='mc-input-test-')
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = (PAGE if self.path == '/' else SCALE_PAGE if self.path == '/scale'
                    else '<p>landed</p>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{srv.server_port}/'
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             '--remote-allow-origins=*', f'--user-data-dir={udd}',
                             '--no-first-run', '--disable-gpu', 'about:blank'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        page = None
        for _ in range(100):
            try:
                targets = json.load(urllib.request.urlopen(
                    f'http://127.0.0.1:{port}/json/list', timeout=1))
                page = next((t for t in targets if t.get('type') == 'page'), None)
                if page:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        assert page, 'devtools endpoint never came up'
        ws = ws_mod.create_connection(page['webSocketDebuggerUrl'], timeout=5)
        ids = iter(range(1, 10_000))

        def call(method, params=None):
            i = next(ids)
            ws.send(json.dumps({'id': i, 'method': method, 'params': params or {}}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get('id') == i:
                    return msg

        def evaluate(expr):
            return call('Runtime.evaluate', {'expression': expr, 'returnByValue': True}
                        )['result']['result'].get('value')

        def wait_for_event(method, timeout=5):
            """Drain messages until one with this CDP `method` arrives (an
            id-less notification, unlike `call`'s id-matched responses) or
            `timeout` elapses. Messages that don't match are discarded — fine
            here because nothing else is in flight while a test waits."""
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    msg = json.loads(ws.recv())
                except Exception:
                    continue
                if msg.get('method') == method:
                    return msg.get('params') or {}
            return None

        load(call, url)  # as _run_cdp does
        for _ in range(50):
            if (evaluate('location.pathname') == '/'
                    and evaluate('document.readyState') == 'complete'):
                break
            time.sleep(0.1)
        yield call, evaluate, wait_for_event
        ws.close()
    finally:
        proc.kill()  # our own PID only
        proc.wait(timeout=10)
        srv.shutdown()


def _send(call, data, page_scale=1.0):
    for method, params in br._input_commands(data, page_scale=page_scale):
        assert 'error' not in call(method, params)


def test_one_mouse_call_clicks_a_link_and_navigates(chromium):
    call, evaluate, _wait = chromium
    assert evaluate('location.pathname') == '/'
    _send(call, {'type': 'mouse', 'x': 50, 'y': 50})
    for _ in range(50):  # a real cross-document navigation, not a hash change
        if evaluate('location.pathname') == '/landed':
            break
        time.sleep(0.1)
    assert evaluate('location.pathname') == '/landed'


def test_key_combos_reach_the_page_with_modifiers(chromium):
    call, evaluate, _wait = chromium
    _send(call, {'type': 'mouse', 'x': 400, 'y': 400})  # focus the page body
    _send(call, {'type': 'key', 'key': 'Ctrl+K'})
    _send(call, {'type': 'key', 'key': 'Alt+ArrowDown'})
    log = evaluate('window.log')
    assert 'Ctrl+k:75' in log
    assert 'Alt+ArrowDown:40' in log


# ---- B2 (gap #3): right-click reaches the page as a real right button -----

def test_right_click_reaches_the_page_as_button_2_not_0(chromium):
    call, evaluate, _wait = chromium
    # Before the B2 fix, `_input_commands` sent buttons=1 (the left-button
    # bit) on every mousePressed regardless of which button — Chromium/the
    # page trust `buttons` for which button is actually down, so a
    # right-click used to report as a LEFT press (e.button/buttons both 0/1)
    # with only the cosmetic `button: 'right'` field ignored by the page.
    _send(call, {'type': 'mouse', 'action': 'click', 'button': 'right',
                'x': 400, 'y': 400})
    log = evaluate('window.mouseLog')
    mousedown = next(e for e in log if e['type'] == 'mousedown')
    contextmenu = next(e for e in log if e['type'] == 'contextmenu')
    # DOM MouseEvent.button: 0=left, 2=right; .buttons bitmask: 1=left, 2=right.
    assert mousedown['button'] == 2 and mousedown['buttons'] == 2
    assert contextmenu['button'] == 2


# ---- B1 (gap #4): file chooser interception + DOM.setFileInputFiles -------

def test_file_chooser_intercepted_and_attach_sets_real_file(chromium, tmp_path):
    call, evaluate, wait_for_event = chromium
    call('Page.enable')  # required for Page.fileChooserOpened to be delivered
    call('Page.setInterceptFileChooserDialog', {'enabled': True})
    src = tmp_path / 'upload-me.txt'
    src.write_text('hello from the live test')

    # Click the <input type=file> at y=120 (see PAGE) — with interception on,
    # this must NOT open a native OS picker (there is none to open headless;
    # the real-world bug was that it opened on the SERVER's desktop) and
    # instead fires Page.fileChooserOpened over this same CDP connection.
    _send(call, {'type': 'mouse', 'x': 10, 'y': 130})
    params = wait_for_event('Page.fileChooserOpened', timeout=5)
    assert params is not None, 'Page.fileChooserOpened never fired — the page blocked on a native picker instead'
    assert params.get('mode') == 'selectSingle'
    backend_node_id = params.get('backendNodeId')
    assert backend_node_id

    resp = call('DOM.setFileInputFiles',
               {'files': [str(src)], 'backendNodeId': backend_node_id})
    assert 'error' not in resp

    assert evaluate("document.getElementById('f').files.length") == 1
    assert evaluate("document.getElementById('f').files[0].name") == 'upload-me.txt'
    assert evaluate("document.getElementById('f').files[0].size") == len('hello from the live test')


# ---- mobile pane: taps must be aimed through the page scale ----------------
# Android, 2026-10-02 (Ron, real phone): the keyboard opened and NO keystroke
# reached the page. The tap that should focus Google's search box never hit it.
# Google, served with no viewport meta, laid out 980px wide and was drawn at
# 0.42x in the 412px pane; the pane aimed in picture px, but Chromium reads
# Input.dispatchMouseEvent x/y as LAYOUT px, so a tap on the box at picture
# (273,147) landed at layout (273,147): nowhere near. Measured on the emulator:
# mousedown clientX/Y == the x/y sent while visualViewport.scale was 0.42.

def _mobile_page(chromium, vw=412, vh=733):
    """Put the fixture's tab in the pane's mobile mode on SCALE_PAGE and return
    the pageScaleFactor Chromium reports on a screencast frame."""
    call, evaluate, wait_for_event = chromium
    call('Page.enable')
    for method, params in (br._mobile_metrics_cmd(vw, vh, 2),
                           ('Emulation.setTouchEmulationEnabled',
                            {'enabled': True, 'maxTouchPoints': 5})):
        assert 'error' not in call(method, params)
    base = evaluate('location.origin')
    load(call, base + '/scale')
    for _ in range(50):
        if (evaluate('location.pathname') == '/scale'
                and evaluate('document.readyState') == 'complete'):
            break
        time.sleep(0.1)
    call('Page.startScreencast', {'format': 'jpeg', 'quality': 40})
    frame = wait_for_event('Page.screencastFrame', timeout=10)
    assert frame, 'no screencast frame'
    return (frame.get('metadata') or {}).get('pageScaleFactor')


def test_mobile_frame_reports_the_zoomed_out_page_scale(chromium):
    scale = _mobile_page(chromium)
    # 412 / 980: the premise of the fix. If a Chromium update starts honouring
    # the scale in Input.dispatchMouseEvent this goes red and the fix is moot.
    assert scale is not None and 0.3 < scale < 0.6


def test_tap_on_the_picture_focuses_the_box_and_edit_types_into_it(chromium):
    call, evaluate, _wait = chromium
    scale = _mobile_page(chromium)
    # Picture position of the textarea's centre (layout 650,350), as the pane
    # computes it from the frame it shows.
    px, py = 650 * scale, 350 * scale
    for action in ('mousePressed', 'mouseReleased'):
        _send(call, {'type': 'mouse', 'action': action, 'x': px, 'y': py,
                     'buttons': 1 if action == 'mousePressed' else 0},
              page_scale=scale)
    assert evaluate('document.activeElement.id') == 'q'
    _send(call, {'type': 'edit', 'delete': 0, 'text': 'hello'})
    assert evaluate("document.getElementById('q').value") == 'hello'


def test_wheel_over_a_scroller_scrolls_that_scroller(chromium):
    call, evaluate, _wait = chromium
    scale = _mobile_page(chromium)
    # Pointer over the inner scroller (layout 250,650) as the picture shows it.
    # Unscaled it would sit over empty body and the inner box would not move.
    _send(call, {'type': 'wheel', 'x': 250 * scale, 'y': 650 * scale,
                 'deltaX': 0, 'deltaY': 100}, page_scale=scale)
    time.sleep(0.5)
    assert evaluate("document.getElementById('s').scrollTop") > 0


def test_wheel_deltas_are_not_rescaled(chromium):
    call, evaluate, _wait = chromium
    scale = _mobile_page(chromium)
    evaluate("document.body.style.height = '3000px'")
    # Chromium turns a delta given in picture px into layout px itself
    # (100 picture px -> 100/scale layout px). Scaling it again here would
    # scroll the page 1/scale^2 -- measured, so pinned.
    _send(call, {'type': 'wheel', 'x': 5, 'y': 5, 'deltaX': 0, 'deltaY': 100},
          page_scale=scale)
    time.sleep(0.5)
    assert abs(evaluate('window.scrollY') - 100 / scale) < 5


def test_input_commands_ignore_a_nonsense_page_scale():
    for bad in (None, 'x', 0, -1, 0.01, 99):
        c = br._input_commands({'type': 'mouse', 'action': 'mousePressed', 'x': 10, 'y': 20}, page_scale=bad)
        assert (c[0][1]['x'], c[0][1]['y']) == (10, 20)
    c = br._input_commands({'type': 'mouse', 'action': 'mousePressed', 'x': 10, 'y': 20}, page_scale=0.5)
    assert (c[0][1]['x'], c[0][1]['y']) == (20, 40)
