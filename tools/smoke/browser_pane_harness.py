#!/usr/bin/env python
"""Real-backend harness for browser-pane smokes — NOT a Clayrune server.

Every other browser-pane smoke stubs /api/browser/* and feeds hand-written
SSE, which is exactly how MC-976's black pane shipped: the stubs said frames
arrive, the real backend sent none. This serves the REAL browser_routes
blueprint (real headless Chromium, real CDP reader, real SSE) plus the real
static/js/browser-pane.js, on its own port, with every profile/download root
redirected into a temp dir so it can never touch a real signed-in profile.

It deliberately does NOT import server.py (that would start schedulers,
stewards, the reaper...). Only the blueprint.

  python tools/smoke/browser_pane_harness.py <port or 0> <tmpdir>

Also serves two test pages from a SECOND port (the pane refuses its own
origin): /page.html (a coloured page) and /popup.html (window.open()).
Prints `READY <port> <page_port>` once listening. Kills every Chromium it
launched on exit (SIGTERM/Ctrl-C/stdin EOF).
"""
import http.server
import os
import sys
import threading
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

port = int(sys.argv[1])
tmp = Path(sys.argv[2])
tmp.mkdir(parents=True, exist_ok=True)

from flask import Flask, request  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402
from mc.blueprints import browser_routes as br  # noqa: E402
from mc.state import browser_sessions  # noqa: E402

# Bench knob: MC_BENCH_CONFIG='{"browser_stream_max_fps": 60}' overlays config.json keys.
import json  # noqa: E402
from mc import state  # noqa: E402
state.CONFIG.update(json.loads(os.environ.get('MC_BENCH_CONFIG') or '{}'))

if os.environ.get('MC_SMOKE_LANG_CONTROLS'):
    from mc import browser_display_flags
    _display_args = browser_display_flags.display_args

    def _language_aware_args(*args, **kwargs):
        return [*_display_args(*args, **kwargs),
                '--enable-blink-features=LangAttributeAwareFormControlUI']

    browser_display_flags.display_args = _language_aware_args

br._profiles_root = lambda: str(tmp / 'profiles')
br._named_profiles_root = lambda: str(tmp / 'profiles_named')
br._downloads_root = lambda: str(tmp / 'downloads')

registered = {}


def _register(proc, name, proc_type, session_id, project_id, command_preview=''):
    # Same signature as agent_routes._register_process on purpose: a caller
    # that does not match it fails here the way it fails in production.
    registered[proc.pid] = {'name': name, 'type': proc_type, 'session_id': session_id}
    # The temporary registry is test state; also expose our owned Chromium PID
    # to the real Process Manager so the operator can monitor the smoke.
    register_url = os.environ.get('MC_TEST_PROCESS_REGISTER_URL')
    if not register_url:
        return  # Standalone CI uses only the temporary registry.
    body = json.dumps({'pid': proc.pid, 'name': 'Browser smoke Chromium',
                       'project_id': 'mission_control',
                       'command': 'browser_pane_harness.py isolated Chromium'}).encode()
    req = urllib.request.Request(register_url,
                                 data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=5) as response:
        if response.status != 200:
            raise RuntimeError('Browser smoke process registration failed')


def _unregister(pid):
    registered.pop(pid, None)


app = Flask(__name__, static_folder=str(REPO / 'static'), static_url_path='/static')
app.register_blueprint(br.bp)
# Exercise the real download allowlist with the harness's own upload root.
from mc.blueprints import project_routes  # noqa: E402
project_routes.UPLOADS_DIR = tmp / 'uploads'
project_routes._DATA_ROOT = str(tmp)
project_routes.load_projects = lambda: []
app.add_url_rule('/api/serve-file', view_func=project_routes.serve_file)
from mc import browser_input_timing  # noqa: E402
app.register_blueprint(browser_input_timing.bp)
from mc.blueprints import browser_clipboard_routes  # noqa: E402
app.register_blueprint(browser_clipboard_routes.bp)

# A request carrying X-Harness-Agent is an agent in a manual chat, so a smoke can
# drive the real element/act routes beside the real dashboard ones.
from mc import caller_attribution as ca  # noqa: E402
from mc.blueprints import browser_act_routes, browser_elements_routes  # noqa: E402
app.register_blueprint(browser_elements_routes.bp)
app.register_blueprint(browser_act_routes.bp)
_real_attribution = ca.request_attribution


def _attribution(req, *a, **k):
    if not req.headers.get('X-Harness-Agent'):
        return _real_attribution(req, *a, **k)
    state.agent_sessions['harness-agent'] = {'session_id': 'harness-agent', 'trigger_type': 'manual'}
    return ca.Attribution(ca.ATTRIBUTED, 'harness-agent', 1, 'harness')


ca.request_attribution = _attribution


@app.route('/_harness/crash/<sid>', methods=['POST'])
def _crash(sid):
    # Simulates a pane Chromium dying under a live session (what a lost
    # profile lock or a crash looks like to the pane). Only ever a process
    # this harness itself launched.
    s = browser_sessions.get(sid)
    if not s:
        return {'error': 'unknown session'}, 404
    s['proc'].kill()
    return {'ok': True}


@app.route('/_harness/raw_resize/<sid>', methods=['POST'])
def _raw_resize(sid):
    # MC-1197: resize the active tab's window the way a page or Chromium itself
    # can (no stop+start after it, unlike the pane's own fit), so a smoke can
    # check the reader's Page.frameResized re-arm delivers a frame at the new size.
    s = browser_sessions.get(sid)
    if not s:
        return {'error': 'unknown session'}, 404
    b = request.get_json(silent=True) or {}
    win = s['cdp'].request('Browser.getWindowForTarget', {'targetId': s['active_target_id']})
    s['cdp'].request('Browser.setWindowBounds', {'windowId': win['windowId'],
                     'bounds': {'width': int(b.get('w', 1136)), 'height': int(b.get('h', 700))}})
    return {'ok': True, 'frame_seq': s.get('frame_seq', 0)}


@app.route('/_harness/session/<sid>')
def _session_state(sid):
    # What a failing smoke needs to say WHY: the view the server is fitting
    # to, what it measured, and the last error it swallowed.
    s = browser_sessions.get(sid)
    if not s:
        return {'error': 'unknown session'}, 404
    return {'view': s.get('view'), 'frame': [s.get('frame_w'), s.get('frame_h')],
            'live_url': s.get('live_url'),
            'page_scale': s.get('page_scale'),
            'desktop_site': s.get('desktop_site'), 'device_mode': s.get('device_mode'),
            'mobile': s.get('mobile'), 'ua': (s.get('ua_override') or {}).get('userAgent'),
            'window_chrome': {str(k): v for k, v in (s.get('window_chrome') or {}).items()},
            'clip_frames': len((s.get('clip') or {}).get('frames') or {}),
            'error': s.get('error'), 'dpr': s.get('dpr'),
            'frame_seq': s.get('frame_seq', 0), 'frame_b64_len': len(s.get('frame') or ''),
            # browser_frame_guard's episode: `since` is set while the frame and the
            # override disagree (a mobile launch can sit there ~1-2.5s before it heals).
            'frame_guard_since': (s.get('frame_guard') or {}).get('since')}


@app.route('/_harness/registered')
def _registered():
    return {'registered': [dict(v, pid=k) for k, v in registered.items()]}


@app.route('/_harness/date-picker/<sid>')
def _date_picker(sid):
    prompt = browser_sessions.get(sid, {}).get('date_picker') or {}
    return {key: prompt.get(key) for key in ('id', 'target_id')}


@app.route('/_harness/device/<sid>')
def _device_state(sid):
    session = browser_sessions.get(sid)
    if not session or not session.get('frame_seq'):
        return {'ready': False}
    ok, value = br._cdp_evaluate(session, "JSON.stringify({width: innerWidth, height: innerHeight, "
        "touch: navigator.maxTouchPoints, mobile: navigator.userAgentData?.mobile, "
        "ua: navigator.userAgent, site: document.getElementById('site')?.textContent})")
    return {'ready': ok, 'device': json.loads(value) if ok and isinstance(value, str) else None}


@app.route('/')
def _shell():
    # The viewport meta is what the real app's index.html carries: without it a
    # phone WebView lays the shell out ~980px wide and `_bpIsMobile()` reads
    # false. (Playwright desktop/hasTouch smokes are unaffected by it.)
    return """<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
    <body style="margin:0;background:#333">
    <div id="modal-layer"></div><div id="minimized-tray"></div>
    <script>window.nextModalZ = 100;
      window.showToast ??= text => document.body.dataset.toast = text;
      // What live-connections.js reads from index.html; the pane asks it for its stream.
      var openModals = new Map(), focusedModalId = null, agentEventSources = {},
        activeAgentTab = {}, splitAgentTab = {}, _sendInFlight = {};</script>
    <script type="module" src="/static/js/live-connections.js"></script>
    <script type="module" src="/static/js/browser-pane.js"></script>
    <script type="module" src="/static/js/browser-pane-clipboard.js"></script></body>"""


PAGES = {
    '/page.html': b"""<!doctype html><title>Harness page</title>
      <body style="margin:0;background:#1565c0;color:#fff;font:40px sans-serif">
      <h1 id="h">harness page</h1></body>""",
    # NO <meta name=viewport>: under mobile emulation Chromium lays this out
    # 980px wide and draws it zoomed out (the Google-home-page situation).
    '/scale.html': b"""<!doctype html><title>Scale</title>
      <body style="margin:0;background:#222;color:#fff;font:40px sans-serif">
      <textarea id="q" style="position:absolute;left:500px;top:300px;width:300px;height:100px"
        oninput="document.getElementById('out').textContent='typed:'+this.value"></textarea>
      <div id="out" style="position:absolute;left:20px;top:20px">typed:</div>
      <div id="vv" style="position:absolute;left:20px;top:80px;font-size:20px"></div>
      <script>setInterval(function(){var v=window.visualViewport;
        document.getElementById('vv').textContent='vv:'+[v.pageLeft,v.pageTop,v.scale,scrollX,scrollY,innerWidth,innerHeight].map(function(x){return Math.round(x*100)/100}).join(',')},100)</script></body>""",
    # Typing probe: a full-page textarea whose page background changes colour
    # with the number of characters typed, so a screencast frame says exactly how
    # many keystrokes it contains. Has a viewport meta (no page-scale zoom).
    '/type.html': b"""<!doctype html><title>Type</title>
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <body style="margin:0;background:rgb(0,0,0)">
      <textarea id="q" autofocus style="position:fixed;inset:0;width:100%;height:100%;border:0;
        outline:0;background:transparent;color:#fff;font:24px sans-serif;resize:none"
        oninput="var n=this.value.length;document.body.style.background=
          'rgb('+(n*37)%256+','+(n*91)%256+','+(n*53)%256+')'"></textarea></body>""",
    # Dense, constantly-repainting page for bench-browser-pane-fps.mjs: ~700 colour-varied
    # text rows (seeded, so every run draws the same pixels) scrolled 9px per animation
    # frame, so the screencast has something new to send on every vsync -- the worst
    # case the transport has to carry.
    '/dense.html': b"""<!doctype html><title>Dense</title>
      <body style="margin:0;background:#fff;font:16px monospace"><div id="r"></div><script>
      var s=12345;function rnd(){s=(s*1103515245+12345)&0x7fffffff;return s/0x7fffffff}
      var h='';for(var i=0;i<700;i++){h+='<div style="white-space:nowrap">';
        for(var j=0;j<4;j++){h+='<span style="color:hsl('+Math.floor(rnd()*360)+',70%,35%);background:hsl('+
          Math.floor(rnd()*360)+',60%,'+(80+Math.floor(rnd()*18))+'%)">'+Math.floor(rnd()*1e9).toString(36)+'&nbsp;abcdef </span>'}
        h+='</div>'}
      document.getElementById('r').innerHTML=h;
      (function f(){window.scrollBy(0,9);if(scrollY+innerHeight>=document.body.scrollHeight-20)scrollTo(0,0);
        requestAnimationFrame(f)})()</script></body>""",
    '/popup.html': b"""<!doctype html><title>Opener</title>
      <body style="margin:0;background:#2e7d32;color:#fff;font:40px sans-serif">
      <button id="b" style="font-size:40px"
        onclick="var w=window.open('about:blank','p','width=500,height=500');
                 setTimeout(function(){w.location='/page.html'},300)">open popup</button></body>""",
}


# /ua.html answers by User-Agent, the way Google does: a phone UA gets a page
# with a viewport meta, anything else gets the desktop one (NO meta, so it is
# laid out 980px wide). `ua_hits` records which one each request got, in order,
# so a smoke can see a desktop load FOLLOWED BY a mobile one (the reload).
ua_hits = []
ua_strings = []
UA_MOBILE = b"""<!doctype html><title>UA</title>
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <body style="margin:0;background:#00695c;color:#fff;font:40px sans-serif"><h1 id="site">MOBILE-SITE</h1></body>"""
UA_DESKTOP = b"""<!doctype html><title>UA</title>
  <body style="margin:0;background:#4527a0;color:#fff;font:40px sans-serif"><h1 id="site">DESKTOP-SITE</h1>
  <div style="width:980px;height:1400px"></div></body>"""


@app.route('/_harness/uahits')
def _uahits():
    return {'hits': list(ua_hits), 'uas': list(ua_strings)}


class _Pages(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/ua.html':
            mobile = 'Mobile' in (self.headers.get('User-Agent') or '')
            ua_hits.append('mobile' if mobile else 'desktop')
            ua_strings.append(self.headers.get('User-Agent'))
            body = UA_MOBILE if mobile else UA_DESKTOP
        else:
            body = PAGES.get(path)
        self.send_response(200 if body else 404)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(body or b'nope')

    def log_message(self, *a):
        pass


# Keep the dashboard listener bound while the OS chooses the sample site's
# port. On Windows the two listeners could claim the same freed port.
server = make_server('127.0.0.1', port, app, threaded=True)
port = server.server_port
br.wire(register_process_fn=_register, unregister_process_fn=_unregister,
        popen_flags=0, startupinfo=None, server_port=port, uploads_dir=str(tmp / 'uploads'))
pages = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Pages)
threading.Thread(target=pages.serve_forever, daemon=True).start()


def _teardown():
    for s in list(browser_sessions.values()):
        try:
            br._kill_browser_session(s)
        except Exception as e:
            print(f'[harness] teardown failed: {e}', flush=True)


def _stdin_watch():
    # The .mjs parent closes our stdin when it exits, however it exits.
    try:
        sys.stdin.read()
    finally:
        _teardown()
        os._exit(0)


threading.Thread(target=_stdin_watch, daemon=True).start()
print(f'READY {port} {pages.server_address[1]}', flush=True)
try:
    server.serve_forever()
finally:
    _teardown()
