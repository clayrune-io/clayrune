"""Content URLs for the dashboard's native modules and static files."""

import hashlib
import io
import json
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from flask import abort, send_file


_CONTENT_TOKEN = re.compile(r'h[0-9a-f]{20}')
_ASSET_TAG = re.compile(r'((?:src|href)=")((/static/[^"?]+)(?:\?[^"\s]*)?)(")')
_ASSET_DIRS = ('js', 'css', 'backgrounds', 'desk-icons')
_CONTROL_FILES = {'index.html', 'sw.js', 'manifest.json'}


def _token(data: bytes) -> str:
    return 'h' + hashlib.sha256(data).hexdigest()[:20]


@lru_cache(maxsize=2048)
def _file_token(path: Path, stamp: tuple[int, int, int]) -> str:
    return _token(path.read_bytes())


def _content_urls(root: Path, files: Iterable[Path]) -> dict[str, str]:
    urls = {}
    for path in sorted(files):
        if path.suffix not in {'.js', '.css', '.svg', '.png', '.webp', '.wasm'}:
            continue
        try:
            stat = path.stat()
            token = _file_token(path, (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
        except FileNotFoundError:
            # A checkout can replace a file between the directory scan and read.
            continue
        url = '/static/' + quote(path.relative_to(root).as_posix())
        urls[url] = f'{url}?v={token}'
    return urls


def icon_urls(root: Path) -> dict[str, str]:
    return _content_urls(root, root.glob('icon*.*'))


def asset_urls(root: Path) -> dict[str, str]:
    urls = icon_urls(root)
    paths = (path for directory in _ASSET_DIRS for path in (root / directory).rglob('*.*'))
    urls.update(_content_urls(root, paths))
    return urls


def deploy_version(root: Path, urls: dict[str, str]) -> str:
    # This token is only for the reload prompt. It is never an asset URL.
    digest = hashlib.sha256(json.dumps(urls, separators=(',', ':')).encode())
    for name in ('index.html', 'manifest.json', 'sw.js'):
        digest.update((root / name).read_bytes())
    return digest.hexdigest()[:20]


def render_index(html: str, urls: dict[str, str]) -> str:
    html = _ASSET_TAG.sub(lambda m: m[1] + urls.get(m[3], m[2]) + m[4], html)
    # URL-like keys are resolved against the document. A relative module import
    # and a direct script tag therefore converge on the same content URL.
    manifest = json.dumps({'imports': urls}, separators=(',', ':')).replace('<', '\\u003c')
    return html.replace('<!-- DASHBOARD_ASSETS -->', f'<script type="importmap" id="dashboard-assets">{manifest}</script>', 1)


def serve_content_asset(root: Path, relative: str, version: str):
    """Serve immutable bytes only if they actually match the requested hash."""
    if relative in _CONTROL_FILES or not _CONTENT_TOKEN.fullmatch(version):
        return None
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        abort(404)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        abort(404)
    if _token(data) != version:
        abort(404)
    response = send_file(io.BytesIO(data), download_name=path.name, etag=version, max_age=31536000)
    response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return response
