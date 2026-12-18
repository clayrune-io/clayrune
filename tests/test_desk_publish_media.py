"""Pictures and video on an automatic Desk post (X and a LinkedIn organization).

The HTTP layer is a fake X and a fake LinkedIn that answer in the shapes the
platforms document (see the module docstrings of `mc/desk_publish_media_x.py`
and `mc/desk_publish_media_linkedin.py` for the pages and dates), and refuse a
request whose shape is wrong. The publisher's own request functions run for real;
only `urllib.request.urlopen` is replaced. Reuses the tick tests' world (fake
vault, store, accounts). No test reaches a network.
"""
import base64
import email.message
import json
import struct
import time
import urllib.error
from datetime import timedelta
from io import BytesIO
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from PIL import Image

from mc import desk_media_approval as _approval
from mc import desk_oauth as _oauth
from mc import desk_pieces as _pieces
from mc import desk_publish as _publish
from mc import desk_publish_media as _media
from mc import desk_publish_media_linkedin as _li
from mc import desk_publish_media_x as _x
from mc import desk_tick as _tick
from mc import secrets_store
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, _li_ready, campaign, edit_store, go, ledger, stored, version, world,
)

DEFAULT_SCOPE = 'tweet.read tweet.write users.read media.write offline.access'
REAL_POST_TWEET = _publish._post_tweet          # the world fixture swaps these for a recorder
REAL_POST_LINKEDIN = _publish._post_linkedin
MB = 1024 * 1024


# -- files --------------------------------------------------------------------------------

def png(tag: bytes = b'a', width=8, height=8, pad=0) -> bytes:
    return (b'\x89PNG\r\n\x1a\n' + struct.pack('>I4sII', 13, b'IHDR', width, height) + b'\x08\x02\x00\x00\x00'
            + b'\x00' * 4 + b'IDAT' + tag + b'\x00' * pad)


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack('>I4s', 8 + len(body), kind) + body


def mp4(seconds: float = 5, payload=2000, brand=b'isom') -> bytes:
    mvhd = box(b'mvhd', struct.pack('>IIIII', 0, 0, 0, 1000, int(seconds * 1000)) + b'\x00' * 80)
    return (box(b'ftyp', brand + b'\x00\x00\x00\x00' + b'isom') + box(b'moov', mvhd)
            + box(b'mdat', b'v' * payload))


def gif(frames=3) -> bytes:
    head = b'GIF89a' + struct.pack('<HH', 4, 4) + b'\x00\x00\x00'
    frame = b'\x2c' + b'\x00' * 8 + b'\x00' + b'\x02' + b'\x01\x00' + b'\x00'
    return head + frame * frames + b'\x3b'


def webm() -> bytes:
    return b'\x1a\x45\xdf\xa3' + b'\x00' * 200


def attach(w, piece, name, data, *, kind='image', aid=None):
    path = w.tmp / 'uploads' / name
    path.write_bytes(data)
    aid = aid or name.split('.')[0]
    edit_store(lambda s: s['pieces'][piece].setdefault('assets', []).append(
        {'id': aid, 'kind': kind, 'title': name, 'path': str(path)}))
    return path


# -- the fake platforms ----------------------------------------------------------------------

class _Resp:
    def __init__(self, body=None, headers=None):
        self._raw = b'' if body is None else json.dumps(body).encode('utf-8')
        self.headers = email.message.Message()          # case-insensitive, like the real response
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(url, code, body):
    return urllib.error.HTTPError(url, code, 'error', email.message.Message(), BytesIO(json.dumps(body).encode()))


class Api:
    """X (`api.x.com/2`) and LinkedIn (`api.linkedin.com/rest` + the upload hosts).
    `calls` is the ordered log of (method, route); `fail` maps a route to an HTTP
    status that route answers with."""

    def __init__(self, tmp_path=None):
        self.calls: list[tuple[str, str]] = []
        self.unexpected: list[str] = []
        self.fail: dict[str, int] = {}
        self.status_script: list[str] = []        # states X / LinkedIn answer, in order, while processing
        self.on_call = None                       # hook(route), to change a file mid-upload
        self.image_info = None                    # a `processing_info` the picture upload answers with
        self.finalize_without_info = False        # X's finalize answer with no `processing_info`
        self.create_answer = None                 # callable -> response (or raises), for the final create call
        self.x_uploads: dict[str, dict] = {}
        self.tweets: list[dict] = []
        self.posts: list[dict] = []
        self.li_puts: dict[str, dict] = {}
        self.li_media: dict[str, dict] = {}
        self.li_finalize: list[dict] = []
        self.sleeps: list = []
        self.token_seen: set[str] = set()
        self._next = 1000

    def _id(self):
        self._next += 1
        return str(self._next)

    def routes(self, method=None):
        return [r for m, r in self.calls if method in (None, m)]

    # urllib.request.urlopen replacement
    def __call__(self, req, timeout=None):
        method, url = req.get_method(), req.full_url
        hdrs = {k.lower(): v for k, v in req.header_items()}
        body = req.data
        u = urlparse(url)
        route = f'{u.scheme}://{u.netloc}{u.path}' + (f'?{u.query}' if u.query else '')
        self.calls.append((method, route))
        if self.on_call:
            self.on_call(route)
        for pattern, status in self.fail.items():
            if pattern in route:
                raise _http_error(url, status, {'detail': f'stub refused {pattern}'})
        if u.netloc == 'api.x.com':
            return self._x(method, u, hdrs, body, url)
        if u.netloc == 'api.linkedin.com':
            return self._linkedin(method, u, hdrs, body, url)
        if u.netloc == 'www.linkedin.com':
            return self._li_upload(method, u, hdrs, body, url)
        self.unexpected.append(route)
        raise AssertionError(f'unexpected host {route}')

    # -- X ---------------------------------------------------------------------------------
    def _x(self, method, u, hdrs, body, url):
        assert hdrs['authorization'].startswith('Bearer ')
        self.token_seen.add(hdrs['authorization'])
        path = u.path
        if method == 'POST' and path == '/2/media/upload':
            data = json.loads(body)
            assert set(data) == {'media', 'media_category'} and data['media_category'] in ('tweet_image', 'tweet_gif')
            mid = self._id()
            self.x_uploads[mid] = {'bytes': base64.b64decode(data['media']), 'category': data['media_category']}
            body = {'id': mid, 'media_key': f'3_{mid}', 'size': len(self.x_uploads[mid]['bytes']),
                    'expires_after_secs': 86400}
            if self.image_info is not None:
                body['processing_info'] = self.image_info
            return _Resp({'data': body})
        if method == 'POST' and path == '/2/media/upload/initialize':
            data = json.loads(body)
            assert set(data) == {'media_type', 'total_bytes', 'media_category'}
            assert data['media_type'] in ('video/mp4', 'video/quicktime', 'image/gif')
            mid = self._id()
            self.x_uploads[mid] = {'init': data, 'segments': {}, 'finalized': False}
            return _Resp({'data': {'id': mid, 'media_key': f'7_{mid}', 'expires_after_secs': 86400}})
        if method == 'POST' and path.startswith('/2/media/upload/') and path.endswith('/append'):
            mid = path.split('/')[4]
            data = json.loads(body)
            assert set(data) == {'media', 'segment_index'}
            raw = base64.b64decode(data['media'])
            assert len(raw) <= 4 * MB, 'a JSON segment must stay within the documented 4 MB'
            self.x_uploads[mid]['segments'][data['segment_index']] = raw
            return _Resp({'data': {'expires_at': 1}})
        if method == 'POST' and path.startswith('/2/media/upload/') and path.endswith('/finalize'):
            mid = path.split('/')[4]
            up = self.x_uploads[mid]
            assert sorted(up['segments']) == list(range(len(up['segments']))), 'segments must be 0,1,2...'
            up['bytes'] = b''.join(up['segments'][i] for i in sorted(up['segments']))
            assert len(up['bytes']) == up['init']['total_bytes']
            up['finalized'] = True
            if self.finalize_without_info:
                return _Resp({'data': {'id': mid, 'size': len(up['bytes'])}})
            info = {'state': 'pending', 'check_after_secs': 1}       # X answers a chunked upload this way
            return _Resp({'data': {'id': mid, 'size': len(up['bytes']), 'processing_info': info}})
        if method == 'GET' and path == '/2/media/upload':
            q = parse_qs(u.query)
            assert q['command'] == ['STATUS'] and q['media_id'][0] in self.x_uploads
            step = self.status_script.pop(0) if self.status_script else 'succeeded'
            if isinstance(step, dict):                     # a scripted body, to answer in a shape X does not document
                return _Resp(step)
            info = {'state': step}
            if step in ('pending', 'in_progress'):
                info['check_after_secs'] = 1
            return _Resp({'data': {'id': q['media_id'][0], 'processing_info': info}})
        if method == 'POST' and path == '/2/tweets':
            data = json.loads(body)
            ids = (data.get('media') or {}).get('media_ids') or []
            for mid in ids:
                assert mid in self.x_uploads, 'a tweet may only carry an uploaded media id'
            self.tweets.append(data)
            if self.create_answer is not None:
                return self.create_answer()
            return _Resp({'data': {'id': f'9{len(self.tweets)}', 'text': data['text']}})
        if method == 'GET' and path == '/2/users/me':
            return _Resp({'data': {'username': 'clayrune'}})
        self.unexpected.append(f'{method} {u.path}')
        raise AssertionError(f'unexpected X call {method} {u.path}')

    # -- LinkedIn --------------------------------------------------------------------------
    def _linkedin(self, method, u, hdrs, body, url):
        assert hdrs['linkedin-version'] == _publish.LINKEDIN_API_VERSION
        assert hdrs['x-restli-protocol-version'] == '2.0.0' and hdrs['authorization'].startswith('Bearer ')
        action = parse_qs(u.query).get('action', [''])[0]
        path = u.path
        if method == 'POST' and path == '/rest/images' and action == 'initializeUpload':
            data = json.loads(body)['initializeUploadRequest']
            assert data == {'owner': 'urn:li:organization:777'}
            n = self._id()
            urn = f'urn:li:image:C{n}'
            self.li_media[urn] = {'kind': 'images', 'upload': f'https://www.linkedin.com/dms-uploads/img{n}'}
            return _Resp({'value': {'uploadUrlExpiresAt': 1, 'uploadUrl': self.li_media[urn]['upload'],
                                    'image': urn}})
        if method == 'POST' and path == '/rest/videos' and action == 'initializeUpload':
            data = json.loads(body)['initializeUploadRequest']
            assert data['owner'] == 'urn:li:organization:777' and data['uploadCaptions'] is False
            assert data['uploadThumbnail'] is False
            size, n = data['fileSizeBytes'], self._id()
            urn = f'urn:li:video:C{n}'
            part = 4 * MB
            parts = [{'firstByte': a, 'lastByte': min(a + part, size) - 1,
                      'uploadUrl': f'https://www.linkedin.com/dms-uploads/vid{n}-{i}'}
                     for i, a in enumerate(range(0, size, part))]
            self.li_media[urn] = {'kind': 'videos', 'parts': parts, 'size': size}
            return _Resp({'value': {'uploadUrlsExpireAt': 1, 'video': urn, 'uploadInstructions': parts,
                                    'uploadToken': 'tok'}})
        if method == 'POST' and path == '/rest/videos' and action == 'finalizeUpload':
            data = json.loads(body)['finalizeUploadRequest']
            self.li_finalize.append(data)
            return _Resp({})
        if method == 'GET' and path.startswith(('/rest/images/', '/rest/videos/')):
            urn = unquote(path.rsplit('/', 1)[1])
            assert urn in self.li_media
            state = self.status_script.pop(0) if self.status_script else 'AVAILABLE'
            return _Resp({'status': state})
        if method == 'POST' and path == '/rest/posts':
            data = json.loads(body)
            assert data['author'] == 'urn:li:organization:777'
            self.posts.append(data)
            if self.create_answer is not None:
                return self.create_answer()
            return _Resp(None, {'x-restli-id': f'urn:li:share:{len(self.posts)}'})
        self.unexpected.append(f'{method} {u.path}')
        raise AssertionError(f'unexpected LinkedIn call {method} {u.path}')

    def _li_upload(self, method, u, hdrs, body, url):
        assert method == 'PUT' and u.path.startswith('/dms-uploads/')
        is_video = u.path.startswith('/dms-uploads/vid')
        if is_video:
            assert 'authorization' not in hdrs, 'LinkedIn video part uploads take no OAuth token'
        else:
            assert hdrs['authorization'].startswith('Bearer ')
        assert hdrs['content-type'] == 'application/octet-stream'
        self.li_puts[url] = {'bytes': body}
        return _Resp(None, {'ETag': f'"etag-{len(self.li_puts)}"'} if is_video else {})   # HTTP ETags are quoted


@pytest.fixture
def api(monkeypatch, world):
    _signed_in(world, monkeypatch, DEFAULT_SCOPE)
    a = Api()
    monkeypatch.setattr('urllib.request.urlopen', a)
    monkeypatch.setattr(_publish, '_post_tweet', REAL_POST_TWEET)
    monkeypatch.setattr(_publish, '_post_linkedin', REAL_POST_LINKEDIN)
    monkeypatch.setattr(_x, '_sleep', a.sleeps.append)
    monkeypatch.setattr(_li, '_sleep', a.sleeps.append)
    yield a
    assert a.unexpected == []


def x_post(world, name_data, *, kind='post', **piece_kw):
    """A reviewed X post carrying the given files [(name, bytes, asset kind)]."""
    campaign(world)
    piece, vid = version(world, kind=kind, **piece_kw)
    for name, data, akind in name_data:
        attach(world, piece, name, data, kind=akind)
    return piece, vid


def li_post(world, monkeypatch, name_data, *, kind='post'):
    _li_ready(world, monkeypatch)
    campaign(world, accounts=('ch-li',))
    piece, vid = version(world, account='ch-li', body='Company update', kind=kind)
    for name, data, akind in name_data:
        attach(world, piece, name, data, kind=akind)
    return piece, vid


# -- X: pictures -----------------------------------------------------------------------------

def test_one_picture_goes_out_with_the_post_on_x(world, api):
    data = png(b'one')
    piece, vid = x_post(world, [('a.png', data, 'image')])
    v = go(world, piece, vid)
    assert [m for m, _ in api.calls if m == 'POST'] and api.routes('POST') == [
        'https://api.x.com/2/media/upload', 'https://api.x.com/2/tweets']
    up = next(iter(api.x_uploads.values()))
    assert up['bytes'] == data and up['category'] == 'tweet_image'
    assert api.tweets == [{'text': 'We shipped restore points.', 'media': {'media_ids': list(api.x_uploads)}}]
    assert v['state'] == 'verified_published' and v['receipt']['media'] == ['a']


def test_several_pictures_keep_the_approved_order(world, api):
    files = [('p1.png', png(b'1'), 'image'), ('p2.png', png(b'2'), 'image'), ('p3.png', png(b'3'), 'image')]
    piece, vid = x_post(world, files)
    v = go(world, piece, vid)
    ids = list(api.x_uploads)
    assert [api.x_uploads[i]['bytes'] for i in ids] == [f[1] for f in files]
    assert api.tweets[0]['media']['media_ids'] == ids and len(ids) == 3
    assert v['receipt']['media'] == ['p1', 'p2', 'p3']


def test_a_text_only_post_is_unchanged(world, api):
    campaign(world)
    piece, vid = version(world)
    go(world, piece, vid)
    assert api.routes('POST') == ['https://api.x.com/2/tweets'] and 'media' not in api.tweets[0]


# -- X: video ------------------------------------------------------------------------------------

def test_a_video_is_uploaded_in_segments_and_polled_until_x_has_processed_it(world, api):
    data = mp4(seconds=12, payload=3 * MB + 100)                 # more than one 3 MB segment
    piece, vid = x_post(world, [('clip.mp4', data, 'video')], kind='video')
    api.status_script = ['in_progress', 'succeeded']
    v = go(world, piece, vid)
    posts = api.routes('POST')
    assert posts[0] == 'https://api.x.com/2/media/upload/initialize'
    assert posts[1:-2] == [f'https://api.x.com/2/media/upload/{next(iter(api.x_uploads))}/append'] * 2
    assert posts[-2].endswith('/finalize') and posts[-1] == 'https://api.x.com/2/tweets'
    assert [r for m, r in api.calls if m == 'GET' and 'STATUS' in r] != []
    up = next(iter(api.x_uploads.values()))
    assert up['bytes'] == data and up['init']['media_category'] == 'tweet_video'
    assert up['init']['media_type'] == 'video/mp4' and up['init']['total_bytes'] == len(data)
    assert api.sleeps == [1, 1]                                   # waited `check_after_secs` between STATUS calls
    assert api.tweets[0]['media']['media_ids'] == list(api.x_uploads)
    assert v['state'] == 'verified_published'


def _waits(v, kind, code):
    """The approval is kept and the version waits (`desk_send_recovery`)."""
    assert v['state'] in ('approved', 'scheduled') and v['approved'], v['state']
    assert v['recovery']['kind'] == kind and v['recovery']['code'] == code, v['recovery']


def test_a_video_x_fails_to_process_posts_nothing(world, api):
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    api.status_script = ['failed']
    v = go(world, piece, vid)
    assert api.tweets == []
    _waits(v, 'retry', 'refit')                                   # MC-1254: re-encoded once


def publish_now(world, piece, vid, *, digest=None):
    from tests.desk_approval_shown import shown
    return world.client.post(f'/api/desk/pieces/{piece}/versions/{vid}/approve',
                             headers={'Origin': 'http://localhost'},
                             json={'scheduled_at': None, 'digest': digest or shown(piece, vid)})


def test_publish_now_releases_one_video_with_legacy_scope_metadata(world, api, policy, monkeypatch):
    _signed_in(world, monkeypatch, DEFAULT_SCOPE, hint_scopes=False)
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    policy('ch-x', post=False)
    edit_store(lambda s: s['campaigns'][CID]['plan'].update(end={'date': '2000-01-01'}))
    rejected = publish_now(world, piece, vid, digest='old digest')
    assert rejected.status_code == 409 and rejected.json['code'] == 'changed_since_shown'
    world.caller['unattended'] = True
    assert publish_now(world, piece, vid).status_code == 403
    assert api.calls == []
    world.caller['unattended'] = False
    response = publish_now(world, piece, vid)
    assert response.status_code == 200, response.json
    record = stored(piece, vid)
    assert record['state'] == 'submitted' and record['receipt']['post_id']
    assert 'permission' in record['receipt']['verify_error']  # a publish click grants no verification read
    assert publish_now(world, piece, vid).status_code == 409
    assert len(api.tweets) == 1 and api.tweets[0]['media']['media_ids']
    # No lasting account grant for another post.
    from mc.desk_connect import permission_check
    with pytest.raises(permission_check.PermissionDenied):
        permission_check.require_publish({'platform': 'x', 'account_id': 'ch-x'})


def test_interrupted_publish_now_is_not_taken_over_by_scheduler(world, api):
    from tests.desk_approval_shown import shown
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    _pieces.approve_version(piece, vid, scheduled_at=None, shown=shown(piece, vid), publish_now=True)
    _tick.run_once(NOW)
    assert stored(piece, vid)['state'] == 'held'
    assert 'interrupted' in stored(piece, vid)['failure']['reason'] and api.calls == []


def test_publish_now_known_missing_grant_offers_reconnect(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write')
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    response = publish_now(world, piece, vid)
    assert response.status_code == 200
    ver = response.json['versions'][0]
    assert ver['state'] == 'failed' and ver['failure']['code'] == 'reconnect'
    assert ver['approved']['publish_now'] and not ver.get('receipt')
    assert api.calls == []


@pytest.mark.parametrize('change', [None, 'attachment', 'account', 'paused'])
def test_refresh_records_no_media_then_reconnect_resumes_same_release(world, api, monkeypatch, change):
    from mc import desk_reconnect_release as reconnect
    _signed_in(world, monkeypatch, DEFAULT_SCOPE, hint_scopes=False)
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    def refresh(**kwargs):
        return _refresh_with(world, monkeypatch, {'access_token': 'fresh', 'expires_in': 7200,
            'scope': 'tweet.write users.read tweet.read offline.access'})['access_token']
    monkeypatch.setattr(_oauth, 'x_token', refresh)
    ver = publish_now(world, piece, vid).json['versions'][0]
    assert ver['state'] == 'failed' and ver['failure']['code'] == 'reconnect' and not api.calls
    release = reconnect.bind('ch-x', {'piece_id': piece, 'version_id': vid,
        'failed_at': ver['failure']['at'], 'digest': ver['approved']['digest']})
    assert not _tick.run_once(NOW)['sent']
    _signed_in(world, monkeypatch, DEFAULT_SCOPE)
    monkeypatch.setattr(_oauth, 'x_token', lambda **kw: 'reconnected')
    if change == 'attachment':
        (world.tmp / 'uploads' / 'clip.mp4').write_bytes(mp4(seconds=12))
    if change in ('attachment', 'account'):
        with pytest.raises(_pieces.PieceError):
            reconnect.resume('another' if change == 'account' else 'ch-x', release)
        assert not api.tweets
        return
    if change == 'paused':
        edit_store(lambda s: s['campaigns'][CID].update(state='paused'))
    reconnect.resume('ch-x', release)
    after = stored(piece, vid)
    if change == 'paused':
        assert after['state'] == 'held' and not api.tweets
    else:
        assert after['approved'] == ver['approved']
        assert after['state'] == 'verified_published' and after['receipt']['post_id'] in after['receipt']['permalink']
        assert len(api.tweets) == 1 and len(ledger()) == 1
    with pytest.raises(_pieces.PieceError):
        reconnect.resume('ch-x', release)


def test_publish_now_keeps_the_dashboard_proof_and_rejects_agent_calls(world, api, monkeypatch):
    from mc.blueprints import desk_routes, local_auth, secrets_routes
    from tests.desk_approval_shown import shown
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    url = f'/api/desk/pieces/{piece}/versions/{vid}/approve'
    body = {'scheduled_at': None, 'digest': shown(piece, vid)}
    assert world.client.post(url, json=body).status_code == 403
    monkeypatch.setattr(desk_routes, '_require_human_passcode', secrets_routes._require_human_passcode)
    monkeypatch.setattr(local_auth, '_local_auth_is_configured', lambda: True)
    monkeypatch.setattr(local_auth, '_local_auth_try_passcode', lambda value: value == 'test-pass')
    response = world.client.post(url, json={**body, 'passcode': 'incorrect'}, headers={'Origin': 'http://localhost'})
    assert response.status_code == 403 and response.json == {'error': 'bad_passcode'}
    assert stored(piece, vid)['state'] == 'needs_review' and api.calls == []


def test_publish_now_reports_x_upload_auth_refusal_without_creating_a_post(world, api, monkeypatch):
    _signed_in(world, monkeypatch, DEFAULT_SCOPE, hint_scopes=False)
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    api.fail['/media/upload/initialize'] = 401
    assert publish_now(world, piece, vid).status_code == 200
    failure = stored(piece, vid)['failure']
    assert failure['code'] == 'reconnect' and failure['reason'] == 'X no longer accepts this sign-in.'
    assert not api.tweets


# -- LinkedIn --------------------------------------------------------------------------------------

def test_one_picture_goes_out_with_the_post_on_linkedin(world, api, monkeypatch):
    data = png(b'li')
    piece, vid = li_post(world, monkeypatch, [('a.png', data, 'image')])
    v = go(world, piece, vid)
    urn = next(iter(api.li_media))
    assert api.posts[0]['content'] == {'media': {'id': urn}}
    assert next(iter(api.li_puts.values()))['bytes'] == data
    assert api.routes('POST')[-1] == 'https://api.linkedin.com/rest/posts'
    assert v['state'] == 'submitted' and v['receipt']['media'] == ['a']


def test_several_pictures_go_out_as_a_multi_image_post_in_order(world, api, monkeypatch):
    piece, vid = li_post(world, monkeypatch, [('p1.png', png(b'1'), 'image'), ('p2.png', png(b'2'), 'image')])
    go(world, piece, vid)
    assert api.posts[0]['content'] == {'multiImage': {'images': [{'id': u} for u in api.li_media]}}
    assert [p['bytes'] for p in api.li_puts.values()] == [png(b'1'), png(b'2')]


def test_a_video_goes_out_in_4mb_parts_with_etags_then_finalize(world, api, monkeypatch):
    data = mp4(seconds=10, payload=4 * MB + 500)
    piece, vid = li_post(world, monkeypatch, [('clip.mp4', data, 'video')], kind='video')
    api.status_script = ['PROCESSING', 'AVAILABLE']
    v = go(world, piece, vid)
    urn = next(iter(api.li_media))
    assert b''.join(p['bytes'] for p in api.li_puts.values()) == data and len(api.li_puts) == 2
    assert api.li_finalize == [{'video': urn, 'uploadToken': 'tok', 'uploadedPartIds': ['etag-1', 'etag-2']}]
    assert api.posts[0]['content'] == {'media': {'id': urn}} and api.sleeps == [3]
    assert v['state'] == 'submitted'


@pytest.mark.parametrize(('status', 'action'), [(401, 'reconnect'), (403, 'reconnect'), (429, 'retry'),
                                              (500, 'retry'), (400, 'media')])
def test_linkedin_rejected_upload_names_the_repair(status, action):
    from mc.desk_publish_media import http_failure
    error = http_failure('LinkedIn', 'upload', _http_error('https://example.test/upload', status, {}))
    assert error.code == action


def test_linkedin_image_upload_failure_posts_nothing(world, api, monkeypatch):
    piece, vid = li_post(world, monkeypatch, [('p1.png', png(b'1'), 'image'), ('p2.png', png(b'2'), 'image')])
    api.fail['/dms-uploads/img'] = 500
    v = go(world, piece, vid)
    assert api.posts == []
    _waits(v, 'retry', 'retry')
    assert 'LinkedIn refused the upload of "p1.png" (HTTP 500)' in v['recovery']['line']


# -- all or nothing ---------------------------------------------------------------------------------

def test_a_refused_file_posts_nothing_and_goes_out_on_the_same_approval(world, api):
    pictures = []
    for name, color in (('p1.png', (10, 20, 30)), ('p2.png', (40, 50, 60))):   # real ones: they are re-encoded
        buf = BytesIO()
        Image.new('RGB', (64, 32), color).save(buf, format='PNG')
        pictures.append((name, buf.getvalue(), 'image'))
    piece, vid = x_post(world, pictures)
    api.fail['/2/media/upload'] = 400
    v = go(world, piece, vid)
    assert api.tweets == []
    _waits(v, 'retry', 'refit')
    api.fail.clear()
    _tick.run_once(NOW + timedelta(minutes=1))                    # MC-1254: no new approval
    again = stored(piece, vid)
    assert len(api.tweets) == 1 and again['state'] == 'verified_published'


def test_the_second_picture_failing_does_not_post_the_first(world, api):
    piece, vid = x_post(world, [('p1.png', png(b'1'), 'image'), ('p2.png', png(b'2'), 'image')])
    seen = []

    def second_fails(route):
        seen.append(route)
        if len(seen) == 2:
            api.fail['/2/media/upload'] = 503
    api.on_call = second_fails
    v = go(world, piece, vid)
    assert api.tweets == [] and len(api.x_uploads) == 1
    _waits(v, 'retry', 'retry')
    assert '"p2.png"' in v['recovery']['line']


def test_a_media_failure_does_not_fall_back_to_text(world, api):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    api.fail['/2/media/upload'] = 500
    go(world, piece, vid)
    assert api.routes('POST') == ['https://api.x.com/2/media/upload'] and api.tweets == []


def test_a_failed_upload_gives_the_reserved_spend_back(world, api):
    from tests.test_desk_tick import ledger
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    api.fail['/2/media/upload'] = 500
    go(world, piece, vid)
    assert ledger() == []


# -- the approval binds the exact media ----------------------------------------------------------------

def test_media_changed_after_approval_is_refused_and_nothing_is_sent(world, api):
    piece, vid = x_post(world, [('a.png', png(b'seen'), 'image')])
    path = world.tmp / 'uploads' / 'a.png'
    _pieces.approve_version(piece, vid, scheduled_at=(NOW + timedelta(hours=3)).isoformat(), now=NOW)
    path.write_bytes(png(b'swapped'))
    with pytest.raises(_publish.PublishError, match='picture or video'):
        _publish.publish({'id': vid, 'platform': 'x', 'body': 'We shipped restore points.',
                          'campaign_id': 'camp-1', 'account_id': 'ch-x'})
    assert api.calls == []


def test_a_file_swapped_while_it_is_being_sent_is_caught_before_the_post(world, api):
    data = mp4(payload=3 * MB + 100)
    piece, vid = x_post(world, [('clip.mp4', data, 'video')], kind='video')
    path = world.tmp / 'uploads' / 'clip.mp4'
    swapped = []

    def swap(route):
        if route.endswith('/initialize') and not swapped:
            swapped.append(path.write_bytes(data[:-1] + b'Z'))    # same size, different bytes
    api.on_call = swap
    v = go(world, piece, vid)
    assert api.tweets == [] and v['state'] == 'failed'
    assert 'was changed while it was being sent' in v['failure']['reason']


def test_media_not_in_the_approval_stamp_is_never_uploaded(world):
    path = world.tmp / 'uploads' / 'a.png'
    path.write_bytes(png())
    piece = {'assets': [{'id': 'a', 'kind': 'image', 'title': 'a.png', 'path': str(path)}]}
    with pytest.raises(_media.MediaUploadError, match='was not part of what was approved'):
        _media.plan(piece, {'approved': {'shown': {'media': []}}})
    with pytest.raises(_media.MediaUploadError, match='was not part of what was approved'):
        _media.plan(piece, {})


# -- scope --------------------------------------------------------------------------------------------

def _signed_in(world, monkeypatch, scope, *, hint_scopes=True):
    """An X sign-in the way connecting records it: the token record in the vault
    and, beside it, non-secret metadata (`hint`) that names the granted scopes."""
    rec = json.dumps({'v': 1, 'access_token': 'oauth-token-1', 'refresh_token': 'r', 'scope': scope,
                      'expires_at': int(time.time()) + 3600, 'client_id': 'c', 'needs_signin': False})
    world.vault.add('oauth.x')
    hint = _oauth._hint(json.loads(rec))
    if not hint_scopes:                                        # a sign-in saved before scopes were recorded
        hint = hint.split(' scopes=')[0]
    world.vault.entries['oauth.x']['hint'] = hint
    monkeypatch.setattr(secrets_store, 'is_locked', lambda: False)
    # conftest blanks `desk_oauth._meta` so no test reads the real vault; give it this one entry
    monkeypatch.setattr(_oauth, '_meta', lambda service, account_id=None: (
        world.vault.entries['oauth.x'] if (service, account_id) == ('x', None) else None))
    real = world.vault.get_secret_value
    monkeypatch.setattr(secrets_store, 'get_secret_value',
                        lambda name, **k: rec if name == 'oauth.x' else real(name, **k))


def test_a_sign_in_without_the_media_scope_cannot_approve_a_picture(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read offline.access')
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert any('reconnect' in p and 'to allow media' in p for p in e.value.problems)
    assert stored(piece, vid)['approved'] is None and api.calls == []


def test_a_sign_in_with_the_media_scope_approves_and_posts_the_picture(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read media offline.access')
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    v = go(world, piece, vid)
    assert v['state'] == 'verified_published' and api.token_seen == {'Bearer oauth-token-1'}
    assert api.tweets[0]['media']['media_ids']


def test_a_sign_in_that_loses_the_scope_before_sending_posts_nothing(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read media offline.access')
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=(NOW + timedelta(hours=3)).isoformat(), now=NOW)
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read offline.access')
    out = _tick.run_once(NOW + timedelta(hours=3, minutes=5))
    ver = stored(piece, vid)
    assert out['sent'] == [] and api.calls == [] and api.tweets == []
    _waits(ver, 'fix', 'reconnect')
    assert ver['recovery']['line'].startswith('Reconnect ') and ver['recovery']['line'].endswith('to allow media.')


# -- limits, named at approval -------------------------------------------------------------------------

def _refusals(world, acc_id, files, kind='post'):
    campaign(world, accounts=('ch-x', 'ch-li'))
    piece, vid = version(world, kind=kind, account=acc_id)
    for name, data, akind in files:
        attach(world, piece, name, data, kind=akind)
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['approved'] is None
    return ' | '.join(e.value.problems)


@pytest.mark.parametrize('acc, files, kind, expect', [
    ('ch-x', [('big.png', png(pad=5 * MB), 'image')], 'post', 'X takes pictures up to 5 MB'),
    ('ch-x', [(f'p{i}.png', png(bytes([65 + i % 20])), 'image') for i in range(21)], 'post',
     'this post has 21 pictures; X takes up to 20'),
    ('ch-x', [('a.png', png(), 'image'), ('v.mp4', mp4(), 'video')], 'post', 'not a mix'),
    ('ch-x', [('v.webm', webm(), 'video')], 'video', 'X takes MP4 or MOV video: convert "v.webm"'),
    ('ch-x', [('v.mp4', mp4(seconds=25 * 60), 'video')], 'video', 'up to 20 minutes unless the account has X Premium'),
    ('ch-x', [('v.mp4', mp4(seconds=0.2), 'video')], 'video', 'needs at least 0.5 seconds'),
    ('ch-x', [('t.png', b'not a picture at all', 'image')], 'post', 'is not a picture or video X can take'),
    ('ch-x', [], 'video', 'a video post but it has no video file attached'),
    ('ch-li', [('v.mov', mp4(brand=b'qt  '), 'video')], 'video', 'LinkedIn takes MP4 video: convert "v.mov"'),
    ('ch-li', [('v.mp4', mp4(seconds=2), 'video')], 'video', 'LinkedIn takes video from 3 seconds to 30 minutes'),
    ('ch-li', [('v.mp4', mp4(seconds=60, payload=10), 'video')], 'video', 'LinkedIn takes video from 75 KB'),
    ('ch-li', [('a.png', png(), 'image'), ('v.mp4', mp4(payload=80_000), 'video')], 'post', 'one video, or pictures'),
    ('ch-li', [('a.png', png(width=7000, height=6000), 'image')], 'post', 'pixels; LinkedIn takes pictures under 36,152,320'),
    ('ch-li', [('a.webp', b'RIFF\x00\x00\x00\x00WEBPVP8 ' + b'\x00' * 40, 'image')], 'post',
     'LinkedIn takes JPG, PNG or GIF pictures: convert "a.webp"'),
    ('ch-li', [('a.gif', gif(frames=251), 'image')], 'post', 'LinkedIn takes a GIF up to 250'),
], ids=['x-5mb', 'x-21-pictures', 'x-mixed', 'x-webm', 'x-20min', 'x-short', 'x-not-media', 'x-video-no-file',
        'li-mov', 'li-short', 'li-small', 'li-mixed', 'li-pixels', 'li-webp', 'li-gif-frames'])
def test_a_limit_is_named_at_approval(world, monkeypatch, acc, files, kind, expect):
    if acc == 'ch-li':
        _li_ready(world, monkeypatch)
    assert expect in _refusals(world, acc, files, kind)


def test_the_old_text_only_refusal_is_gone_for_a_supported_post(world, api):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=(NOW + timedelta(hours=3)).isoformat(), now=NOW)
    assert stored(piece, vid)['state'] == 'scheduled'


def test_a_hand_posted_account_is_never_checked_against_platform_limits(world, api):
    campaign(world, accounts=('ch-blog',))
    piece, vid = version(world, account='ch-blog', kind='video')
    attach(world, piece, 'v.webm', webm(), kind='video')
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved' and api.calls == []


def test_approval_limits_agree_with_the_upload_modules():
    assert _approval.X_PICTURE_BYTES == 5 * MB
    assert -(-_x.SEGMENT_BYTES * 4 // 3) <= 4 * MB          # a base64 segment stays inside X's 4 MB JSON limit
    assert _li.PART_BYTES == 4 * MB                         # the part size LinkedIn's instructions are cut at


# -- fix 1: pictures and video are their own consent -----------------------------------------------

from mc import desk_spend_guard as _spend                      # noqa: E402
from mc import desk_unresolved_holds as _holds                 # noqa: E402
from mc.desk_connect import permission_policy as _policy       # noqa: E402


@pytest.fixture
def policy():
    """Save an explicit Permissions record for an account, the way the editor commits it."""
    _policy._forget_all_for_tests()
    n = []

    def save(account_id, *, post, platform='x', kind='account', media=False):
        route = 'x-oauth' if platform == 'x' else 'linkedin-oauth'
        draft = {'account_id': account_id, 'service': platform, 'account_kind': kind, 'read': False, 'post': post,
                 'scopes': ([{'purpose': 'publish', 'capability': 'post', 'route_id': route}] if post else [])
                 + ([{'purpose': 'publish', 'capability': 'media', 'route_id': route}] if media else [])}
        n.append(1)
        _policy.commit(f'media-test-{len(n)}', draft)
    yield save
    _policy._forget_all_for_tests()


def test_a_post_permission_does_not_cover_pictures_at_approval(world, api, policy):
    policy('ch-x', post=True)
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert any('Permissions allow text posts only' in p for p in e.value.problems)
    assert any("Turn on Pictures and video in" in p and "Permissions" in p for p in e.value.problems)
    assert stored(piece, vid)['approved'] is None and api.calls == []


def test_the_pictures_and_video_switch_turns_the_approval_refusal_into_an_approval(world, api, policy):
    policy('ch-x', post=True)
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError):
        _pieces.approve_version(piece, vid, scheduled_at=None)
    policy('ch-x', post=True, media=True)                          # the person ticks Pictures and video and saves
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['approved'] is not None


def test_a_text_post_with_an_explicit_post_permission_still_approves(world, api, policy):
    policy('ch-x', post=True)
    campaign(world)
    piece, vid = version(world)
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'


def test_media_permission_is_asked_before_any_upload(world, api, policy):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=(NOW + timedelta(hours=3)).isoformat(), now=NOW)
    policy('ch-x', post=True)                                     # saved after Approve: Post only, no media consent
    _tick.run_once(NOW + timedelta(hours=3, minutes=5))
    ver = stored(piece, vid)
    assert api.calls == [] and api.tweets == []                   # not one byte uploaded
    _waits(ver, 'fix', 'media_permission')


def test_post_denied_while_the_upload_runs_makes_no_post(world, api, policy):
    piece, vid = x_post(world, [('p1.png', png(b'1'), 'image'), ('p2.png', png(b'2'), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=(NOW + timedelta(hours=3)).isoformat(), now=NOW)
    saved = []

    def deny_mid_upload(route):
        if route.endswith('/2/media/upload') and not saved:
            saved.append(policy('ch-x', post=False))               # Post switched off after the first upload began
    api.on_call = deny_mid_upload
    _tick.run_once(NOW + timedelta(hours=3, minutes=5))
    ver = stored(piece, vid)
    assert saved and api.tweets == [] and 'https://api.x.com/2/tweets' not in api.routes()
    _waits(ver, 'fix', 'post_permission')


# -- fix 2: an unknown outcome of the final create call is not a failure ------------------------------------

def _unresolved_holds():
    return set(_spend._reservations)


def _held_after(world, api, make_answer, *, media=True):
    """Send one X post whose create call answers `make_answer()`; the version and the holds left."""
    before = _unresolved_holds()
    piece, vid = x_post(world, [('a.png', png(), 'image')] if media else [])
    api.create_answer = make_answer
    v = go(world, piece, vid)
    return piece, vid, v, _unresolved_holds() - before


def _drops(exc):
    def raise_it():
        raise exc
    return raise_it


@pytest.mark.parametrize('answer', [
    lambda: _Resp({'data': {}}),                                                   # 2xx, no id
    lambda: _Resp({}),
    lambda: _Resp({'errors': [{'message': 'something'}]}),
    lambda: _Resp({'data': ['unexpected response']}),
    _drops(TimeoutError('timed out')),
    _drops(urllib.error.URLError('connection reset')),
    _drops(__import__('http.client').client.RemoteDisconnected('closed after send')),
    _drops(ConnectionResetError('reset by peer')),
], ids=['no-id', 'empty-body', 'errors-only', 'malformed-data', 'timeout', 'urlerror', 'dropped-after-send', 'reset'])
@pytest.mark.parametrize('media', [True, False], ids=['with-media', 'text-only'])
def test_an_ambiguous_create_stays_unknown_keeps_its_spend_and_blocks_re_approval(world, api, answer, media):
    piece, vid, v, held = _held_after(world, api, answer, media=media)
    assert v['state'] == 'unknown_outcome'
    assert 'MAY have gone out' in v['failure']['reason']
    assert _holds.total(CID) == _spend.X_POST_COST and not held   # the budget it may have used stays held, in the file
    with pytest.raises(_pieces.PieceError):                           # a plain re-approval is refused
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert len(api.tweets) == 1                                       # and nothing was posted a second time
    _tick.report_posted(piece, vid, url='https://x.com/clayrune/status/1')     # a human settles it
    assert _holds.total(CID) == 0


def test_a_refused_create_is_still_a_plain_failure_that_gives_the_spend_back(world, api):
    piece, vid, v, held = _held_after(world, api, _drops(_http_error('https://api.x.com/2/tweets', 403, {'title': 'no'})))
    assert v['state'] == 'failed' and not v['failure'].get('maybe_posted') and held == set()


# -- round 3, finding 2: a 5xx is not a refusal; the hold is a file row; confirming records the spend ----------

def _accepted_then(status):
    """X creates the post, then a gateway answers `status` instead of the 201."""
    def answer():
        raise _http_error('https://api.x.com/2/tweets', status, {'title': 'gateway'})
    return answer


@pytest.mark.parametrize('status', [500, 502, 503, 504])
def test_a_5xx_on_the_create_after_it_was_sent_is_unknown_and_re_approving_posts_nothing_twice(world, api, status):
    piece, vid, v, held = _held_after(world, api, _accepted_then(status))
    assert len(api.tweets) == 1                                       # X accepted the create
    assert v['state'] == 'unknown_outcome' and 'MAY have gone out' in v['failure']['reason']
    with pytest.raises(_pieces.PieceError):                           # a plain re-approve is refused
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert len(api.tweets) == 1                                       # one post, not two
    assert _holds.total(CID) == _spend.X_POST_COST


@pytest.mark.parametrize('status', [400, 401, 403, 404, 422, 429])
def test_a_4xx_on_the_create_is_a_definitive_refusal_that_gives_the_spend_back(world, api, status):
    piece, vid, v, held = _held_after(world, api, _accepted_then(status))
    if status in (401, 429):      # MC-1254: definitely not posted, and it can be tried again
        _waits(v, 'fix' if status == 401 else 'retry', 'reconnect' if status == 401 else 'retry')
    else:
        assert v['state'] == 'failed' and not v['failure'].get('maybe_posted')
    assert _holds.total(CID) == 0 and held == set()


def test_a_linkedin_5xx_on_the_create_is_unknown_too(world, api, monkeypatch):
    piece, vid = li_post(world, monkeypatch, [('a.png', png(), 'image')])
    api.create_answer = lambda: (_ for _ in ()).throw(_http_error('https://api.linkedin.com/rest/posts', 504, {}))
    v = go(world, piece, vid)
    assert v['state'] == 'unknown_outcome'
    with pytest.raises(_pieces.PieceError):
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert len(api.posts) == 1


def _tight_budget_post(world, api, status=504, *, pid='p1', vid='v1'):
    """A $0.015 campaign budget: room for exactly one X post."""
    piece, vid = version(world, piece=pid, vid=vid)
    api.create_answer = _accepted_then(status)
    return piece, vid


def test_confirming_an_unknown_outcome_as_posted_records_its_spend_and_the_budget_is_gone(world, api):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    piece, vid = _tight_budget_post(world, api)
    assert go(world, piece, vid)['state'] == 'unknown_outcome'
    assert _spend.campaign_budget(CID)['remaining'] == 0              # held while nobody knows
    p2, v2 = version(world, piece='p2', vid='v2', body='A second post.')
    api.create_answer = None
    go(world, p2, v2)
    assert len(api.tweets) == 1                                       # the held budget could not be spent again
    _tick.report_posted(piece, vid, url='https://x.com/clayrune/status/1')     # a human says it did post
    row = next(r for r in ledger() if r['piece_id'] == piece)
    assert row['cost'] == _spend.X_POST_COST                          # recorded as spent, never as $0
    b = _spend.campaign_budget(CID)
    assert b['reserved'] == 0 and b['spent'] == _spend.X_POST_COST and b['remaining'] == 0
    go(world, p2, v2)
    assert len(api.tweets) == 1                                       # and the spent budget cannot be reused


def test_declaring_an_unknown_outcome_not_posted_gives_the_budget_back(world, api):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    piece, vid = _tight_budget_post(world, api)
    assert go(world, piece, vid)['state'] == 'unknown_outcome'
    _publish.release_unresolved(vid)
    assert _holds.total(CID) == 0 and _spend.campaign_budget(CID)['remaining'] == _spend.X_POST_COST


def test_an_unresolved_hold_survives_a_restart(world, api):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    piece, vid = _tight_budget_post(world, api)
    assert go(world, piece, vid)['state'] == 'unknown_outcome'
    on_disk = json.loads(_publish.RECEIPTS_PATH.read_text(encoding='utf-8'))
    assert on_disk['unresolved'][vid]['amount'] == _spend.X_POST_COST
    _spend._reservations.clear()                                      # a restart: every in-memory hold is gone
    assert _spend.campaign_budget(CID)['reserved'] == _spend.X_POST_COST
    p2, v2 = version(world, piece='p2', vid='v2', body='After the restart.')
    api.create_answer = None
    go(world, p2, v2)
    assert len(api.tweets) == 1
    _tick.report_posted(piece, vid, url='https://x.com/i/status/123')
    assert json.loads(_publish.RECEIPTS_PATH.read_text(encoding='utf-8')).get('unresolved') == {}


def test_a_failed_ledger_write_on_confirm_keeps_the_hold(world, api, monkeypatch):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    piece, vid = _tight_budget_post(world, api)
    go(world, piece, vid)
    monkeypatch.setattr('mc.desk.record_published', lambda **k: (_ for _ in ()).throw(OSError('disk full')))
    _tick.report_posted(piece, vid, url='https://x.com/i/status/123')
    assert _holds.total(CID) == _spend.X_POST_COST                    # no row, so the spend is not released


def test_a_linkedin_create_with_no_usable_response_stays_unknown(world, api, monkeypatch):
    piece, vid = li_post(world, monkeypatch, [('a.png', png(), 'image')])
    api.create_answer = _drops(TimeoutError('timed out'))
    v = go(world, piece, vid)
    assert v['state'] == 'unknown_outcome'
    with pytest.raises(_pieces.PieceError):
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert len(api.posts) == 1


@pytest.mark.parametrize('answer', [
    {'errors': [{'message': 'nope'}]},                                             # an errors-only answer
    {'data': {'id': '1'}},                                                         # no processing_info
    {'data': {'id': '1', 'processing_info': {}}},                                  # no state
    {'data': {'id': '1', 'processing_info': {'state': 'unheard_of'}}},             # a state X does not document
    {'data': {'id': '1', 'processing_info': {'state': None}}},
    ['not', 'an', 'object'],
], ids=['errors-only', 'no-info', 'no-state', 'unknown-state', 'null-state', 'not-an-object'])
def test_x_status_that_does_not_say_succeeded_posts_nothing(world, api, answer):
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    api.status_script = [answer]
    v = go(world, piece, vid)
    assert api.tweets == [] and 'https://api.x.com/2/tweets' not in api.routes()
    assert v['state'] == 'failed' and 'nothing was posted' in v['failure']['reason']
    assert not v['failure'].get('maybe_posted')


def test_x_video_with_no_processing_info_at_finalize_is_still_confirmed_by_status(world, api):
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    api.finalize_without_info = True
    v = go(world, piece, vid)
    assert any('STATUS' in r for m, r in api.calls if m == 'GET') and len(api.tweets) == 1
    assert v['state'] == 'verified_published'


def test_x_picture_with_an_unknown_state_posts_nothing(world, api):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    api.image_info = {'state': 'unheard_of'}
    v = go(world, piece, vid)
    assert api.tweets == [] and v['state'] == 'failed'


# -- fix 3: the media scope comes from the recorded grant, never from a credential ------------------------

@pytest.mark.parametrize('scope', ['media', 'media.write'])
def test_both_spellings_of_the_media_scope_approve(world, api, monkeypatch, scope):
    _signed_in(world, monkeypatch, f'tweet.read tweet.write users.read {scope} offline.access')
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'


def test_a_sign_in_that_recorded_no_scopes_is_refused_not_passed(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read media offline.access', hint_scopes=False)
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert any('reconnect' in p and p.endswith('to allow media') for p in e.value.problems)


def test_no_sign_in_at_all_is_refused_not_passed(world, api, monkeypatch):
    monkeypatch.setattr(_oauth, '_meta', lambda service, account_id=None: None)
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert any('reconnect' in p and p.endswith('to allow media') for p in e.value.problems)


def test_approval_opens_no_credential(world, api, monkeypatch):
    reads = []
    real = secrets_store.get_secret_value
    monkeypatch.setattr(secrets_store, 'get_secret_value', lambda name, **k: reads.append(name) or real(name, **k))
    monkeypatch.setattr(_oauth, '_read_record', lambda *a, **k: (_ for _ in ()).throw(AssertionError('record opened')))
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert reads == [] and stored(piece, vid)['state'] == 'approved'


# -- round 3, finding 3: approving opens no credential; a refresh replaces the recorded scopes ----------------

def test_approve_reads_no_credential_even_through_the_vault_probe(world, api, monkeypatch):
    monkeypatch.setattr(secrets_store, 'is_readable', lambda name: pytest.fail(f'Approve opened {name}'))
    monkeypatch.setattr(secrets_store, '_open', lambda *a, **k: pytest.fail('Approve decrypted a credential'))
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'


def test_the_credential_probe_guard_is_not_vacuous(world, api, monkeypatch):
    opened = []
    monkeypatch.setattr(secrets_store, 'is_readable', lambda name: opened.append(name) or True)
    from mc import desk_accounts
    acc = {'id': 'ch-x', 'platform': 'x', 'capability': 'api'}
    desk_accounts.publish_state(acc)                                  # a status card may open the entry
    assert opened == ['oauth.x']
    opened.clear()
    desk_accounts.publish_state(acc, open_entry=False)                # the approval gate may not
    assert opened == []


def _refresh_with(world, monkeypatch, answer):
    """Run `desk_oauth._refresh` against a token endpoint that answers `answer`, and
    record the new vault hint the way `_store_record` does."""
    monkeypatch.setattr(_oauth, '_call', lambda *a, **k: (200, answer))
    monkeypatch.setattr(_oauth, '_client_auth', lambda *a, **k: None)

    def store(service, rec, account_id=None):
        world.vault.entries['oauth.x']['hint'] = _oauth._hint(rec)
    monkeypatch.setattr(_oauth, '_store_record', store)
    rec = {'access_token': 'old', 'refresh_token': 'r', 'client_id': 'c', 'token_endpoint': 'https://api.x.com/2/oauth2/token',
           'scope': 'tweet.read tweet.write users.read media.write offline.access', 'expires_at': 1}
    return _oauth._refresh('x', rec)


def test_a_refresh_that_narrows_the_scope_drops_media_and_approve_asks_to_reconnect(world, api, monkeypatch):
    new = _refresh_with(world, monkeypatch, {'access_token': 'n', 'expires_in': 7200,
                                             'scope': 'tweet.read tweet.write'})
    assert new['scope'] == 'tweet.read tweet.write'
    assert _oauth.granted_scopes('x') == frozenset({'tweet.read', 'tweet.write'})
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    with pytest.raises(_pieces.PieceError) as e:
        _pieces.approve_version(piece, vid, scheduled_at=None)
    assert any('reconnect' in p and p.endswith('to allow media') for p in e.value.problems)


def test_a_refresh_with_no_scope_field_keeps_the_scopes_it_had(world, api, monkeypatch):
    new = _refresh_with(world, monkeypatch, {'access_token': 'n', 'expires_in': 7200})
    assert 'media.write' in new['scope']
    assert 'media.write' in _oauth.granted_scopes('x')
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'


def test_approve_resolves_no_saved_app_reference(world, api, monkeypatch):
    """x.client-id / x.client-secret saved as vault references: the status check
    used to probe (decrypt) them at Approve."""
    from mc import secret_field_refs
    for name in ('x.client-id', 'x.client-secret'):
        world.vault.entries[name] = {'name': name, 'has_field_refs': True, 'allow_unattended': True}
    world.vault.entries['oauth.x']['hint'] += ' app_id_sha256=abc'
    for fn in ('health', 'fingerprint', 'resolve', 'slot'):
        monkeypatch.setattr(secret_field_refs, fn, lambda *a, **k: pytest.fail('Approve resolved a saved app reference'))
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'
    with pytest.raises(BaseException):                                # and the status card still checks them
        _oauth.status('x')


def test_a_504_whose_body_cannot_be_read_is_still_unknown_and_keeps_its_hold(world, api):
    import http.client

    class Truncated:
        def read(self, *a):
            raise http.client.IncompleteRead(b'{"tit', 40)

        def close(self):
            pass

    def answer():
        raise urllib.error.HTTPError('https://api.x.com/2/tweets', 504, 'gateway', email.message.Message(), Truncated())

    campaign(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    piece, vid = version(world)
    api.create_answer = answer
    v = go(world, piece, vid)
    assert v['state'] == 'unknown_outcome' and 'MAY have gone out' in v['failure']['reason']
    assert _holds.total(CID) == _spend.X_POST_COST                    # saved before anything reads the body
    p2, v2 = version(world, piece='p2', vid='v2', body='Another.')
    api.create_answer = None
    go(world, p2, v2)
    assert len(api.tweets) == 1                                       # the held budget was not reused


def test_connecting_records_the_granted_scopes_beside_the_token_not_inside_the_hint_secret(monkeypatch):
    rec = {'access_token': 'SECRET-A', 'refresh_token': 'SECRET-R', 'scope': 'tweet.write media.write',
           'expires_at': 5, 'needs_signin': False}
    hint = _oauth._hint(rec)
    assert 'scopes=tweet.write,media.write' in hint and 'SECRET' not in hint
    monkeypatch.setattr(_oauth, '_meta', lambda service, account_id=None: {'hint': hint})
    assert _oauth.granted_scopes('x') == frozenset({'tweet.write', 'media.write'})
    monkeypatch.setattr(_oauth, '_meta', lambda service, account_id=None: {'hint': 'state=ok exp=5 refresh=yes'})
    assert _oauth.granted_scopes('x') is None


# -- fix 4: LinkedIn finalize takes bare ETags ---------------------------------------------------------------

def test_linkedin_finalize_gets_the_etags_without_their_quotes(world, api, monkeypatch):
    piece, vid = li_post(world, monkeypatch, [('clip.mp4', mp4(seconds=10, payload=4 * MB + 500), 'video')],
                         kind='video')
    go(world, piece, vid)
    assert len(api.li_puts) == 2
    assert api.li_finalize[0]['uploadedPartIds'] == ['etag-1', 'etag-2']
    assert not any('"' in e for e in api.li_finalize[0]['uploadedPartIds'])


# -- fix 5: the documented X video limits the file reveals ------------------------------------------------------

def mp4v(seconds=5, fps=30, w=1280, h=720, payload=2000, codec=b'avc1'):
    """An MP4 with a real video track: frame size, frame rate and codec readable from its boxes."""
    frames, timescale = int(seconds * fps), int(fps) * 100
    ident = struct.pack('>9i', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    tkhd = box(b'tkhd', struct.pack('>IIIIII', 0, 0, 0, 1, 0, int(seconds * 1000)) + b'\x00' * 16 + ident
               + struct.pack('>II', w << 16, h << 16))
    mdhd = box(b'mdhd', struct.pack('>IIIII', 0, 0, 0, timescale, frames * 100))
    hdlr = box(b'hdlr', struct.pack('>II', 0, 0) + b'vide' + b'\x00' * 12)
    stsd = box(b'stsd', struct.pack('>II', 0, 1) + struct.pack('>I4s', 86, codec) + b'\x00' * 6 + b'\x00\x01'
               + b'\x00' * 16 + struct.pack('>HH', w, h) + b'\x00' * 50)
    stts = box(b'stts', struct.pack('>IIII', 0, 1, frames, 100))
    trak = box(b'trak', tkhd + box(b'mdia', mdhd + hdlr + box(b'minf', box(b'stbl', stsd + stts))))
    mvhd = box(b'mvhd', struct.pack('>IIIII', 0, 0, 0, 1000, int(seconds * 1000)) + b'\x00' * 80)
    return box(b'ftyp', b'isom\x00\x00\x00\x00isom') + box(b'moov', mvhd + trak) + box(b'mdat', b'v' * payload)


def test_the_probe_reads_frame_rate_size_and_codec_from_the_video_track(tmp_path):
    from mc import desk_media_probe as probe
    f = tmp_path / 'c.mp4'
    f.write_bytes(mp4v(seconds=5, fps=30, w=1280, h=720))
    facts = probe.probe(f)
    assert (facts['width'], facts['height'], facts['video_codec']) == (1280, 720, 'avc1')
    assert round(facts['fps'], 2) == 30.0 and facts['duration_s'] == 5


@pytest.mark.parametrize('video, expect', [
    (mp4v(fps=120), 'runs at 120 frames per second; X takes video at 60 or fewer'),
    (mp4v(w=2560, h=1440), '2560x1440 pixels; X takes video up to 1920x1200'),
    (mp4v(w=16, h=16), '16x16 pixels; X needs at least 32x32'),
    (mp4v(w=1280, h=300), 'X takes an aspect ratio between 1:3 and 3:1'),
], ids=['fps', 'resolution', 'too-small', 'aspect'])
def test_an_x_video_over_a_documented_limit_is_refused_at_approval(world, api, video, expect):
    assert expect in _refusals(world, 'ch-x', [('v.mp4', video, 'video')], 'video')


@pytest.mark.parametrize('video', [mp4v(fps=60, w=1280, h=720), mp4v(fps=30, w=720, h=1280), mp4v(fps=60, w=32, h=32),
                                    mp4v(w=1920, h=1080), mp4v(w=1200, h=1920)],
                         ids=['60fps', 'portrait', 'smallest', '1080p', 'portrait-1200'])
def test_an_x_video_inside_the_limits_approves(world, api, video):
    campaign(world)
    piece, vid = version(world, kind='video')
    attach(world, piece, 'v.mp4', video, kind='video')
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'


def test_an_x_gif_over_350_frames_is_refused_at_approval(world, api):
    assert 'has 351 frames; X takes an animated GIF up to 350' in _refusals(world, 'ch-x', [('a.gif', gif(frames=351), 'image')])


def test_linkedin_states_no_frame_rate_or_size_limit_so_none_is_applied(world, api, monkeypatch):
    _li_ready(world, monkeypatch)
    campaign(world, accounts=('ch-li',))
    piece, vid = version(world, account='ch-li', kind='video')
    attach(world, piece, 'v.mp4', mp4v(fps=120, w=3840, h=2160, payload=80_000), kind='video')
    _pieces.approve_version(piece, vid, scheduled_at=None)
    assert stored(piece, vid)['state'] == 'approved'
