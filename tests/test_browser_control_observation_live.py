"""Browser observation and form regressions on WebSocket and pipe Chromium."""
from PIL import Image
import pytest

from mc import browser_operate
from mc.blueprints import browser_routes as br

from test_browser_control_lease_live import _identity, _wait, controls, pane, site


def _manual(pane, monkeypatch):
    client, session = pane
    browser_operate.set_enabled(False)
    monkeypatch.setattr(controls, 'classify_caller', lambda *_, **__: (False, 'manual', 'observation-test'))

    def post(route, **data):
        return client.post('/api/browser/' + route, json={'session_id': session['session_id'], **data},
                           headers={'Origin': 'http://localhost:5199'})

    return post, session


def _js(page, expression):
    return page.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True})['result'].get('value')


def test_observed_coordinates_selectors_and_refs_follow_tab_and_document(pane, site, monkeypatch):
    post, session = _manual(pane, monkeypatch)
    target_a = session['active_target_id']
    url = site[0] + '/dashboard'
    page_a = controls.PanePage(session, target_a)
    setup = """document.body.innerHTML =
        '<button id="target" style="position:absolute;top:40px;left:40px;width:80px;height:40px">Click</button>';
        document.getElementById('target').onclick = () => window.clicks++;
        window.clicks = 0;"""
    _js(page_a, setup)
    shot = post('screenshot').json
    observation = post('elements').json
    assert _identity(shot) == _identity(observation)
    assert shot['target_id'] == target_a
    ref = observation['elements'][0]['ref']

    # Two tabs of the same URL have the same selectors and coordinates.
    session['cmd_queue'].put(('_new_tab', {'url': url}))
    target_b = _wait(lambda: session['active_target_id'] != target_a and session['active_target_id'],
                     'the second tab did not activate')
    page_b = controls.PanePage(session, target_b)
    _wait(lambda: _js(page_b, 'document.title') == 'Dashboard page', 'the second document did not load')
    _js(page_b, setup)
    for locator in ({'x': 80, 'y': 60}, {'selector': '#target'}):
        stale = post('act', action='click', **locator, **_identity(shot))
        assert stale.status_code == 409 and stale.json['error'] == 'stale', stale.json
    assert _js(page_b, 'window.clicks') == 0

    new_observation = post('elements').json
    result = post('act', action='click', selector='#target', **_identity(new_observation))
    assert result.status_code == 200 and _js(page_b, 'window.clicks') == 1, result.json

    assert post('tab', action='activate', target_id=target_a).status_code == 200
    _wait(lambda: session['active_target_id'] == target_a, 'the first tab did not activate')
    assert _js(page_a, 'window.clicks') == 0
    page_a.call('Page.reload')
    _wait(lambda: page_a.call('Page.getFrameTree')['frameTree']['frame']['loaderId'] != shot['document_id'],
          'same-URL reload did not commit')
    _js(page_a, setup)
    for locator in ({'x': 80, 'y': 60}, {'selector': '#target'}):
        stale = post('act', action='click', **locator, **_identity(shot))
        assert stale.status_code == 409 and stale.json['error'] == 'stale', stale.json
    stale = post('act', action='click', ref=ref)
    assert stale.status_code == 409 and stale.json['error'] == 'stale_ref', stale.json
    assert _js(page_a, 'window.clicks') == 0


def test_edits_preserve_existing_text_and_verify_live_select_option(pane, monkeypatch):
    post, session = _manual(pane, monkeypatch)
    page = controls.PanePage(session, session['active_target_id'])
    _js(page, """document.body.innerHTML = `
        <input id="number" type="number" value="12">
        <input id="date" type="date" value="2026-12-01">
        <input id="field" value="abcd">
        <div id="editor" contenteditable>abcd</div>
        <select id="choice"><option value="a">A</option><option value="b">B</option></select>`;
        choice.onfocus = () => choice.innerHTML =
            '<option value="b" disabled>Disabled B</option><option value="x">X</option><option value="b">B</option>';
        choice.onchange = () => window.selectedValue = choice.value;
        field.setSelectionRange(1, 3, 'backward');
    """)
    observation = post('elements').json

    def edit(action, selector, value):
        return post('act', action=action, selector=selector, value=value, **_identity(observation))

    for field, original, replacement in (('number', '12', '3'), ('date', '2026-12-01', '2026-12-02')):
        typed = edit('type', '#' + field, replacement)
        assert typed.status_code == 422 and typed.json['error'] == 'unsupported', typed.json
        assert 'use fill' in typed.json['detail'] and _js(page, field + '.value') == original
        fill = edit('fill', '#' + field, replacement)
        assert fill.status_code == 200 and _js(page, field + '.value') == replacement, fill.json

    assert edit('type', '#field', '!').status_code == 200
    assert _js(page, 'field.value') == 'a!bcd'
    _js(page, "editor.focus(); getSelection().setBaseAndExtent(editor.firstChild, 1, editor.firstChild, 3)")
    assert edit('type', '#editor', '!').status_code == 200
    assert _js(page, 'editor.textContent') == 'abc!d'

    for action, value in (('fill', 'b'), ('type', 'B')):
        _js(page, "choice.blur(); choice.innerHTML = '<option value=a>A</option><option value=b>B</option>'")
        changed = edit(action, '#choice', value)
        assert changed.status_code == 200 and changed.json['value'] == 'b', changed.json
        assert _js(page, '[selectedValue, choice.selectedIndex]') == ['b', 2]


@pytest.mark.parametrize('behavior', ['rebuild', 'revert'])
def test_select_commit_survives_event_handlers(pane, monkeypatch, behavior):
    post, session = _manual(pane, monkeypatch)
    page = controls.PanePage(session, session['active_target_id'])
    identity = _identity(post('elements').json)
    for action in ('fill', 'type', 'select'):
        _js(page, """document.body.innerHTML =
            '<select id="choice"><option value="a">A</option><option value="b">B</option></select>';
            window.inputs = [];
            window.changes = [];
            choice.oninput = () => inputs.push(choice.value);
            choice.onchange = () => changes.push(choice.value);
        """)
        if behavior == 'rebuild':
            _js(page, """choice.addEventListener('change', () => {
                choice.replaceChildren(new Option('A', 'a'), new Option('B', 'b'));
                choice.value = 'b';
            });""")
        else:
            _js(page, "choice.addEventListener('input', () => { choice.value = 'a'; })")

        response = post('act', action=action, selector='#choice', value='b', **identity)
        assert response.status_code == 200, response.json
        body = response.json
        assert body['committed'] == 'b'
        post_event_value = 'b' if behavior == 'rebuild' else 'a'
        assert body['post_event_value'] == body['value'] == post_event_value
        assert body['options_rebuilt'] is (behavior == 'rebuild')
        assert _js(page, '[choice.value, inputs, changes]') == [
            post_event_value, ['b'], ['b'] if behavior == 'rebuild' else [],
        ]


def test_full_page_capture_preserves_dashboard_scroll(pane, monkeypatch):
    post, session = _manual(pane, monkeypatch)
    page = controls.PanePage(session, session['active_target_id'])
    _js(page, "document.body.style.height = '2500px'; scrollTo(0, 200);")
    assert _js(page, 'scrollY') == 200
    _js(page, "const paragraph = document.createElement('p'); paragraph.textContent = 'Dashboard selection';"
              "document.body.append(paragraph); getSelection().selectAllChildren(paragraph);")
    assert post('selection', target_id=session['active_target_id']).json == {'text': 'Dashboard selection'}
    call = controls.PanePage.call

    def scroll_at_capture_reply(conn, method, params=None):
        reply = call(conn, method, params)
        if method == 'Page.captureScreenshot':
            response = post('input', type='wheel', x=100, y=100, deltaX=0, deltaY=180)
            assert response.status_code == 200, response.json
            _wait(lambda: _js(page, 'scrollY') == 380, 'dashboard wheel did not scroll to y=380')
        return reply

    monkeypatch.setattr(controls.PanePage, 'call', scroll_at_capture_reply)
    response = post('screenshot', full_page=True)
    assert _js(page, 'scrollY') == 380
    assert response.status_code == 200, response.json
    shot = response.json
    assert shot['mapping_valid'] is False
    assert shot['input_mapping'] is None
    with Image.open(shot['path']) as image:
        assert image.format == 'PNG'


@pytest.fixture
def phone(monkeypatch):
    launch = br._launch_browser

    def mobile(*args, **kwargs):
        return launch(*args, mobile=True, dpr=2, view=(390, 680), **kwargs)

    monkeypatch.setattr(br, '_launch_browser', mobile)


def test_zoomed_mobile_capture_preserves_viewport_and_maps_the_png(phone, pane, monkeypatch):
    post, session = _manual(pane, monkeypatch)
    page = controls.PanePage(session, session['active_target_id'])
    assert session['device_mode'] == 'mobile' and session['dpr'] == 2
    _js(page, """document.head.innerHTML = '<meta name="viewport" content="width=device-width">';
        document.body.style.height = '1800px';
        document.body.innerHTML =
          '<button style="position:absolute;top:580px;left:155px;width:90px;height:40px;background:#d4129a;border:0" id="target"></button>' +
          '<div style="position:absolute;top:1500px;left:110px;width:90px;height:40px;background:#1aab1b"></div>';
        target.onclick = () => target.dataset.hit = 'yes';
        window.scrollTo(0,420);
    """)
    page.call('Emulation.setPageScaleFactor', {'pageScaleFactor': 1.5})
    _wait(lambda: abs(session.get('page_scale', 0) - 1.5) < 0.01, 'the zoomed viewport did not paint')
    geometry = '({x:visualViewport.pageLeft,y:visualViewport.pageTop,scale:visualViewport.scale})'
    assert _js(page, geometry) == {'x': 0, 'y': 420, 'scale': 1.5}

    def capture_and_click(**extra):
        _js(page, 'delete target.dataset.hit')
        before = _js(page, geometry)
        response = post('screenshot', **extra)
        assert response.status_code == 200, response.json
        shot = response.json
        assert shot['mapping_valid'] is True
        assert _js(page, geometry) == pytest.approx(before, abs=0.5)
        with Image.open(shot['path']) as image:
            pixels = image.convert('RGB')
            box = pixels.getchannel('G').point(lambda value: 255 if value == 18 else 0).getbbox()
            if extra.get('full_page'):
                assert pixels.getpixel((300, 3040)) == (26, 171, 27)
        assert box
        m = shot['input_mapping']
        x = m['offset_x'] + (box[0] + box[2]) / 2 * m['scale_x']
        y = m['offset_y'] + (box[1] + box[3]) / 2 * m['scale_y']
        clicked = post('act', action='click', x=x, y=y, **_identity(shot))
        assert clicked.status_code == 200, clicked.json
        _wait(lambda: _js(page, 'target.dataset.hit') == 'yes', 'the mapped click missed the target')

    for variant in ({}, {'selector': '#target'}, {'full_page': True}):
        capture_and_click(**variant)

    before = _js(page, geometry)
    call = controls.PanePage.call

    def fail_after_capture(conn, method, params=None):
        reply = call(conn, method, params)
        if method == 'Page.captureScreenshot':
            raise RuntimeError('fixture capture failure')
        return reply

    with monkeypatch.context() as fault:
        fault.setattr(controls.PanePage, 'call', fail_after_capture)
        refused = post('screenshot', full_page=True)
    assert refused.status_code == 502 and refused.json['error'] == 'cdp_error'
    assert _js(page, geometry) == pytest.approx(before, abs=0.5)

    # Scroll after the capture snapshot and the server's geometry check,
    # just before the renderer receives the conditional restoration script.
    call = controls.PanePage.call
    intervening_view = None

    def scroll_before_restore(conn, method, params=None):
        nonlocal intervening_view
        if method == 'Runtime.evaluate' and 'captured.layoutX' in params['expression']:
            _js(page, "scrollTo({left:0, top:650, behavior:'instant'})")
            intervening_view = _js(page, geometry)
        return call(conn, method, params)

    with monkeypatch.context() as interleave:
        interleave.setattr(controls.PanePage, 'call', scroll_before_restore)
        response = post('screenshot', full_page=True)
    assert intervening_view is not None
    assert _js(page, geometry) == intervening_view
    assert response.status_code == 200 and response.json['mapping_valid'] is False, response.json

    _js(page, "scrollTo({left:0, top:420, behavior:'instant'})")
    page.call('Input.synthesizeScrollGesture', {'x': 110, 'y': 80, 'xDistance': -75, 'yDistance': -86,
                                                'speed': 1500, 'gestureSourceType': 'mouse'})
    assert _js(page, geometry)['x'] > 60
    capture_and_click(full_page=True)
