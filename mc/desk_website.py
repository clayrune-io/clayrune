"""Local configuration and page rendering for Desk's own-website connection."""
from __future__ import annotations

import hashlib
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from mc.desk_pieces import _resolve_under_uploads, asset_kind_for

KIND = 'own_website'


class WebsiteError(ValueError):
    pass


def is_website(account: dict | None) -> bool:
    return bool(account and account.get('platform') == 'blog' and account.get('account_kind') == KIND)


def config(account: dict) -> dict:
    if account.get('capability') != 'direct':
        raise WebsiteError('Set the owned website account to direct publishing.')
    saved = account.get('website')
    required = ('repo', 'post_template', 'index', 'build', 'deploy')
    if not isinstance(saved, dict) or any(not isinstance(saved.get(k), str) or not saved[k].strip() for k in required):
        raise WebsiteError('Set the site repository, post template, index, build and deploy commands in the local account configuration.')
    branch = saved.get('branch', 'main')
    marker = saved.get('index_marker', '<!-- desk-posts -->')
    if not isinstance(branch, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9/_-]*', branch):
        raise WebsiteError('Set a valid website source branch.')
    if not isinstance(marker, str) or not marker:
        raise WebsiteError('Set the index insertion marker.')
    repo = Path(saved['repo'])
    if not repo.is_absolute() or not repo.is_dir():
        raise WebsiteError('Set an existing absolute site repository folder.')
    url = urlsplit(str(account.get('identity') or ''))
    if url.scheme != 'https' or not url.hostname or url.username or url.password:
        raise WebsiteError('Use the HTTPS blog address as the account identity.')
    return {**{k: saved[k] for k in required}, 'branch': branch, 'marker': marker,
            'origin': f'{url.scheme}://{url.netloc}', 'extensionless': saved.get('extensionless') is True}


def fingerprint(account: dict) -> str:
    raw = json.dumps(account.get('website'), sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _path(root: Path, name: str) -> Path:
    rel = Path(name)
    path = root / rel
    if rel.anchor or '..' in rel.parts or path.resolve() != path or any(part.casefold() == '.git' for part in rel.parts):
        raise WebsiteError('Template, index and assets must be ordinary files inside the site worktree.')
    return path


def prepare(root: Path, site: dict, piece: dict, version: dict, body: str) -> tuple[list[str], str, str]:
    """Stage only the approved page, its index entry and its checked attachments."""
    title = (piece.get('title') or '').strip()
    if not title:
        raise WebsiteError('Give the blog post a title before publishing.')
    key = hashlib.sha256(version['id'].encode()).hexdigest()[:16]
    slug = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:80].rstrip('-') or 'post'
    matches = list(root.glob(f'blog-*-{key}.html'))
    if len(matches) > 1:
        raise WebsiteError('The site contains more than one page for this Desk version. Reconcile the duplicate files.')
    name = matches[0].name if matches else f'blog-{slug}-{key}.html'
    page = _path(root, name)
    template = _path(root, site['post_template']).read_text(encoding='utf-8')
    if any(token not in template for token in ('{{title}}', '{{body}}')):
        raise WebsiteError('Add {{title}} and {{body}} to the post template.')
    index = _path(root, site['index'])
    if index == page:
        raise WebsiteError('Choose a separate index page for the post listing.')
    index_html = index.read_text(encoding='utf-8')
    if index_html.count(site['marker']) != 1:
        raise WebsiteError('The index insertion marker must appear once in the index page.')
    url = f"{site['origin']}/{page.stem if site['extensionless'] else name}"
    description = ' '.join(body.split())[:220]
    date = (piece.get('created_at') or '')[:10]
    paragraphs = [f'<p>{html.escape(p).replace(chr(10), "<br>")}</p>' for p in re.split(r'\n\s*\n', body) if p]
    paths = []
    approved = dict(version['approved']['shown']['media'])
    for number, asset in enumerate(piece.get('assets') or [], 1):
        src = _resolve_under_uploads(asset['path'])
        kind = asset_kind_for(src.name)
        if kind not in ('image', 'video'):
            raise WebsiteError('Replace the attachment with a supported picture or video.')
        route = f'assets/desk-{key}-{number}{src.suffix.lower()}'
        dest = _path(root, route)
        dest.parent.mkdir(exist_ok=True)
        digest = hashlib.sha256()
        if dest.exists() and not matches:
            raise WebsiteError('An asset path already exists for this post. Reconcile the site files.')
        with src.open('rb') as source, dest.open('rb' if matches else 'xb') as target:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
                if matches:
                    if target.read(len(chunk)) != chunk:
                        raise WebsiteError('The existing site asset differs from the approved attachment.')
                else:
                    target.write(chunk)
            if (matches and target.read(1)) or digest.hexdigest() != approved.get(asset['id']):
                raise WebsiteError('An attachment changed after approval. Review the post again.')
        paths.append(route)
        media_name = html.escape(str(asset.get('title') or src.name), quote=True)
        paragraphs.append(f'<img src="/{route}" alt="{media_name}">' if kind == 'image'
                          else f'<video src="/{route}" controls preload="metadata" aria-label="{media_name}"></video>')
    escaped_title = html.escape(title)
    values = {'title': escaped_title, 'body': '\n'.join(paragraphs), 'url': html.escape(url),
              'description': html.escape(description), 'date': html.escape(date)}
    rendered = re.sub(r'\{\{(title|body|url|description|date)\}\}', lambda m: values[m[1]], template)
    entry_key = f'<!-- desk-post:{key} -->'
    if matches:
        if page.read_text(encoding='utf-8') != rendered or entry_key not in index_html:
            raise WebsiteError('This version already has different committed site files. Reconcile those files before trying again.')
        return [], url, title
    if entry_key in index_html:
        raise WebsiteError('The index already lists this version but its page is missing. Reconcile the site files.')
    entry = (f'\n{entry_key}\n<a class="post-card" href="./{name}">'
             f'<h3>{escaped_title}</h3><p>{html.escape(description)}</p></a>\n')
    page.write_text(rendered, encoding='utf-8')
    index.write_text(index_html.replace(site['marker'], site['marker'] + entry, 1), encoding='utf-8')
    return [name, site['index'], *paths], url, title


class _Title(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == 'title':
            self.inside = True

    def handle_endtag(self, tag):
        if tag == 'title':
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.parts.append(data)


def confirm(url: str, title: str) -> None:
    """A positive HTTP read-back names the published post in its page title."""
    import requests

    with requests.get(url, timeout=(5, 10), allow_redirects=False, stream=True) as response:
        if response.status_code != 200:
            raise WebsiteError(f'The post URL returned HTTP {response.status_code}. Check the deploy and the public post URL.')
        parser = _Title()
        head = bytearray()
        for chunk in response.iter_content(chunk_size=8192):
            head.extend(chunk)
            if b'</title>' in head.lower() or len(head) >= 65536:
                break
        parser.feed(head.decode(response.encoding or 'utf-8', errors='replace'))
        actual = ' '.join(''.join(parser.parts).split())
        if actual != ' '.join(title.split()):
            raise WebsiteError('The post URL returned a different page title. Check the deploy and the public post URL.')
