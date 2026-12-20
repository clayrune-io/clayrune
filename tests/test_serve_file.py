"""Deep-link file serving — /api/serve-file.

Verifies the allowlist (project roots + uploads/media, NOT the data root), the
secrets denylist, and the traversal guard. Ron's scope, 2026-07-15: "project
files only + a secrets denylist".
"""
import importlib

import pytest


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import server
    from mc.blueprints import project_routes as pr
    from mc.blueprints import local_auth as la

    # Loopback is auth-exempt; point the passcode file at nothing so LAN is the
    # only gated path (test_client requests come from 127.0.0.1 anyway).
    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')

    proj = tmp_path / 'proj'
    (proj / 'sub').mkdir(parents=True)
    (proj / 'report.log').write_text('hello log', encoding='utf-8')
    (proj / 'sub' / 'nested.txt').write_text('nested', encoding='utf-8')
    (proj / '.env').write_text('SECRET=1', encoding='utf-8')
    (proj / 'server.pem').write_text('KEY', encoding='utf-8')
    (proj / 'aws_credentials.json').write_text('{}', encoding='utf-8')
    (proj / 'viewer.html').write_text('<html>model</html>', encoding='utf-8')

    data_root = tmp_path / 'root'
    uploads = data_root / 'data' / 'uploads'
    media = data_root / 'data' / 'media'
    uploads.mkdir(parents=True); media.mkdir(parents=True)
    (uploads / 'shot.png').write_bytes(b'\x89PNG')
    (uploads / 'upload.html').write_text('<html>upload</html>', encoding='utf-8')
    (data_root / 'data' / 'projects').mkdir(parents=True)
    (data_root / 'data' / 'projects' / 'secret.json').write_text('{"k":1}', encoding='utf-8')

    clayrune_home = tmp_path / 'clayrune-home'
    clayrune_home.mkdir()
    (clayrune_home / 'inside.html').write_text('<html>vault</html>', encoding='utf-8')
    monkeypatch.setenv('CLAYRUNE_HOME', str(clayrune_home))

    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'other.txt').write_text('nope', encoding='utf-8')

    monkeypatch.setattr(pr, 'UPLOADS_DIR', uploads)
    monkeypatch.setattr(pr, '_DATA_ROOT', data_root)
    monkeypatch.setattr(pr, 'load_projects',
                        lambda: [{'id': 'p', 'project_path': str(proj)}])

    server.app.config['TESTING'] = True
    return server.app.test_client(), {
        'proj': proj, 'uploads': uploads, 'media': media,
        'data_root': data_root, 'outside': outside,
        'clayrune_home': clayrune_home,
    }


def _get(c, path, **qs):
    from urllib.parse import urlencode
    q = urlencode({'path': str(path), **qs})
    return c.get(f'/api/serve-file?{q}')


def test_serves_a_project_file(client):
    c, d = client
    r = _get(c, d['proj'] / 'report.log')
    assert r.status_code == 200
    assert r.data == b'hello log'
    # Download by default.
    assert 'attachment' in r.headers.get('Content-Disposition', '')
    assert 'report.log' in r.headers.get('Content-Disposition', '')


def test_inline_flag(client):
    c, d = client
    r = _get(c, d['proj'] / 'report.log', inline='1')
    assert r.status_code == 200
    assert 'attachment' not in r.headers.get('Content-Disposition', '')


def test_serves_nested_project_file(client):
    c, d = client
    assert _get(c, d['proj'] / 'sub' / 'nested.txt').status_code == 200


def test_serves_uploads_and_media(client):
    c, d = client
    assert _get(c, d['uploads'] / 'shot.png').status_code == 200
    # media dir is allowed even though empty of this exact file → 404 (allowed, absent)
    assert _get(c, d['media'] / 'ghost.png').status_code == 404


@pytest.mark.parametrize('name', ['.env', 'server.pem', 'aws_credentials.json'])
def test_secrets_are_denied_even_inside_a_project(client, name):
    c, d = client
    assert _get(c, d['proj'] / name).status_code == 403


def test_data_root_records_are_not_reachable(client):
    """The whole data root is NOT allowlisted — only uploads/media under it."""
    c, d = client
    r = _get(c, d['data_root'] / 'data' / 'projects' / 'secret.json')
    assert r.status_code == 403


def test_outside_allowlist_denied(client):
    c, d = client
    assert _get(c, d['outside'] / 'other.txt').status_code == 403


def test_traversal_cannot_escape(client):
    c, d = client
    sneak = str(d['proj'] / '..' / 'outside' / 'other.txt')
    assert _get(c, sneak).status_code == 403


def test_missing_file_404(client):
    c, d = client
    assert _get(c, d['proj'] / 'nope.xyz').status_code == 404


def test_no_path_400(client):
    c, d = client
    assert c.get('/api/serve-file').status_code == 400


# ── Inline-HTML gate (MC backlog 503edfe4) ───────────────────────────────────
# A prior fix forced every ?inline=1 HTML/SVG/XML request to download instead,
# unconditionally — closing the same-origin-fetch hole (Wren, 2026-09-15) but
# also breaking model-web-viewer's per-model HTML pages. Narrowed: inline HTML
# is allowed from a registered project's own dir, never from uploads/media,
# and never from inside ~/.clayrune even via a project path.

def test_inline_html_renders_from_a_project_dir(client):
    c, d = client
    r = _get(c, d['proj'] / 'viewer.html', inline='1')
    assert r.status_code == 200
    assert 'attachment' not in r.headers.get('Content-Disposition', '')


def test_inline_html_downloads_from_uploads(client):
    c, d = client
    r = _get(c, d['uploads'] / 'upload.html', inline='1')
    assert r.status_code == 200
    assert 'attachment' in r.headers.get('Content-Disposition', '')


def test_inline_html_downloads_from_clayrune_home_even_via_project_path(client, monkeypatch):
    c, d = client
    from mc.blueprints import project_routes as pr
    # A misconfigured project pointed straight at ~/.clayrune — still must not
    # get same-origin HTML execution against vault state.
    monkeypatch.setattr(
        pr, 'load_projects',
        lambda: [{'id': 'p', 'project_path': str(d['clayrune_home'])}])
    r = _get(c, d['clayrune_home'] / 'inside.html', inline='1')
    assert r.status_code == 200
    assert 'attachment' in r.headers.get('Content-Disposition', '')


# ── Sandboxing CSP on inline active documents ────────────────────────────────
# Noma Security's SneakPeek (2026-10-14): an agent-written page opened from a
# project dir must not be able to call back into Clayrune's own APIs. The
# project-dir gate above still lets that HTML render inline; the CSP sandbox
# takes away its same-origin powers.

def _csp(r):
    return r.headers.get('Content-Security-Policy', '')


def _directive(csp, name):
    return next((p.strip() for p in csp.split(';') if p.strip().startswith(name)), '')


def test_inline_project_html_is_sandboxed_but_keeps_scripts(client):
    c, d = client
    r = _get(c, d['proj'] / 'viewer.html', inline='1')
    assert r.status_code == 200
    assert 'attachment' not in r.headers.get('Content-Disposition', '')
    csp = _csp(r)
    assert csp.startswith('sandbox allow-scripts ')
    assert 'allow-same-origin' not in csp           # opaque origin
    assert "default-src 'none'" in csp
    # No fetch/XHR back at Clayrune, not even no-cors.
    connect = _directive(csp, 'connect-src')
    assert "'self'" not in connect and 'http' not in connect
    # model-web-viewer's pages: CDN module script + embedded data: glTF.
    assert 'https:' in _directive(csp, 'script-src')
    assert 'data:' in connect
    assert r.headers.get('X-Content-Type-Options') == 'nosniff'


@pytest.mark.parametrize('name,body', [
    ('pic.svg', '<svg xmlns="http://www.w3.org/2000/svg"><script>fetch("/api/projects")</script></svg>'),
    ('feed.xml', '<?xml version="1.0"?><a/>'),
    ('page.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"></html>'),
])
def test_inline_project_svg_xml_xhtml_are_sandboxed(client, name, body):
    c, d = client
    (d['proj'] / name).write_text(body, encoding='utf-8')
    r = _get(c, d['proj'] / name, inline='1')
    assert r.status_code == 200
    assert 'attachment' not in r.headers.get('Content-Disposition', '')
    csp = _csp(r)
    if name.endswith('.xhtml'):
        # XHTML is an HTML page from a project dir: same policy as .html.
        assert csp.startswith('sandbox allow-scripts ')
    else:
        assert csp.startswith('sandbox;')
        assert 'script-src' not in csp and "default-src 'none'" in csp


def _page_csp(client):
    c, d = client
    csp = _csp(_get(c, d['proj'] / 'viewer.html', inline='1'))
    assert 'allow-same-origin' not in csp and "'self'" not in _directive(csp, 'connect-src')
    return csp


def test_project_page_new_tab_link_opens_an_ordinary_tab(client):
    sandbox = _directive(_page_csp(client), 'sandbox').split()
    assert 'allow-popups' in sandbox and 'allow-popups-to-escape-sandbox' in sandbox


def test_project_page_download_link_works(client):
    assert 'allow-downloads' in _directive(_page_csp(client), 'sandbox').split()


def test_project_page_shows_pictures_served_by_clayrune(client):
    assert "'self'" in _directive(_page_csp(client), 'img-src').split()


def test_downloads_and_inert_inline_types_get_no_csp(client):
    c, d = client
    assert _csp(_get(c, d['proj'] / 'viewer.html')) == ''                 # download
    assert _csp(_get(c, d['uploads'] / 'upload.html', inline='1')) == ''  # forced download
    r = _get(c, d['proj'] / 'report.log', inline='1')
    assert _csp(r) == '' and r.headers.get('X-Content-Type-Options') == 'nosniff'


def test_file_named_attachment_is_still_sandboxed(client):
    c, d = client
    (d['proj'] / 'attachment.html').write_text('<html></html>', encoding='utf-8')
    r = _get(c, d['proj'] / 'attachment.html', inline='1')
    assert not r.headers.get('Content-Disposition', '').startswith('attachment')
    assert _csp(r).startswith('sandbox allow-scripts ')


def test_serve_image_svg_is_sandboxed_without_scripts(client):
    """serve-image's allowlist adds the whole data root; its .svg must never run
    script on Clayrune's origin when opened as a page."""
    c, d = client
    svg = d['uploads'] / 'evil.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>',
                   encoding='utf-8')
    r = c.get('/api/serve-image', query_string={'path': str(svg)})
    assert r.status_code == 200 and r.mimetype == 'image/svg+xml'
    assert _csp(r).startswith('sandbox;') and 'script-src' not in _csp(r)
    # Raster images are unchanged apart from nosniff.
    r = c.get('/api/serve-image', query_string={'path': str(d['uploads'] / 'shot.png')})
    assert r.status_code == 200 and _csp(r) == ''


def test_attachment_route_html_is_sandboxed_without_scripts(client):
    c, d = client
    (d['uploads'] / 'att.html').write_text('<script>1</script>', encoding='utf-8')
    r = c.get('/api/attachments/att.html')
    assert r.status_code == 200
    assert _csp(r).startswith('sandbox;') and 'script-src' not in _csp(r)
    r = c.get('/api/attachments/shot.png')
    assert r.status_code == 200 and _csp(r) == ''
