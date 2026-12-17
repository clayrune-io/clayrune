from pathlib import Path

from flask import Flask

from mc.dashboard_assets import asset_urls, deploy_version, render_index, serve_content_asset


def test_only_changed_files_get_new_urls(tmp_path: Path):
    scripts = tmp_path / 'js'
    scripts.mkdir()
    (scripts / 'entry.js').write_text("import './nested.js'", encoding='utf-8')
    nested = scripts / 'nested.js'
    nested.write_text('export const x = 1;', encoding='utf-8')
    html = '<!-- DASHBOARD_ASSETS --><script type="module" src="/static/js/entry.js"></script>'
    for name in ('index.html', 'manifest.json', 'sw.js'):
        (tmp_path / name).write_text(html, encoding='utf-8')

    before = asset_urls(tmp_path)
    version = deploy_version(tmp_path, before)
    nested.write_text('export const x = 2;', encoding='utf-8')
    after = asset_urls(tmp_path)
    entry, child = '/static/js/entry.js', '/static/js/nested.js'
    assert before[entry] == after[entry]
    assert before[child] != after[child]
    assert deploy_version(tmp_path, after) != version
    served = render_index(html, after)
    assert f'"{child}":"{after[child]}"' in served
    assert f'src="{after[entry]}"' in served
    assert served.index('type="importmap"') < served.index('type="module"')


def test_immutable_response_requires_matching_content(tmp_path: Path):
    css = tmp_path / 'css'
    css.mkdir()
    style = css / 'entry.css'
    style.write_text('body {}', encoding='utf-8')
    app = Flask(__name__, static_folder=str(tmp_path), static_url_path='/static')

    @app.get('/asset/<path:file>/<version>')
    def asset(file, version):
        return serve_content_asset(tmp_path, file, version)

    client = app.test_client()
    url = asset_urls(tmp_path)['/static/css/entry.css']
    version = url.split('?v=')[1]
    request_url = f'/asset/css/entry.css/{version}'
    response = client.get(request_url)
    assert response.data == b'body {}'
    assert response.cache_control.immutable
    assert client.get(request_url, headers={'If-None-Match': response.headers['ETag']}).status_code == 304
    style.write_text('body {color: navy;}', encoding='utf-8')
    stale = client.get(request_url)
    assert stale.status_code == 404
    assert not stale.cache_control.immutable
