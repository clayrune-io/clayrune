"""A campaign label's colour: optional, a name from a fixed palette of ten.

Pinned: the server stores a palette name and refuses anything else on create and
on PATCH (leaving the record as it was); a campaign without one has no `color`
key at all; the page's palette and the server's list are the same ten names, and
each value reads at 3:1 or better against the Desk's light and dark surfaces.
"""
import re
import sys
from pathlib import Path

import pytest
from flask import Flask

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc.blueprints import desk_routes  # noqa: E402
from mc import desk as _desk  # noqa: E402
from mc import desk_campaign_color  # noqa: E402

PROJECTS = [{'id': 'alpha', 'name': 'Alpha'}]


@pytest.fixture
def client(tmp_path):
    app = Flask(__name__)
    app.config['TESTING'] = True
    desk_routes.wire(
        load_projects_fn=lambda: PROJECTS,
        load_project_fn=lambda pid: next((p for p in PROJECTS if p['id'] == pid), None),
        store_path=tmp_path / 'desk.json',
        signals_path=tmp_path / 'desk_signals.jsonl',
    )
    app.register_blueprint(desk_routes.bp)
    return app.test_client()


def _label(**kw):
    body = {'id': 'camp-label-1', 'state': 'draft', 'projectId': 'alpha', 'goal': {'current': 0},
            'plan': {'title': 'Launch week', 'accounts': []}, 'map': {'stop': 'how', 'done': []}}
    body.update(kw)
    return body


def _stored():
    return next((c for c in _desk.list_campaigns() if c['id'] == 'camp-label-1'), None)


def test_a_label_stores_its_colour_and_answers_with_it(client):
    r = client.post('/api/desk/campaigns?shape=v1', json=_label(color='teal'))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['color'] == 'teal'
    assert _stored()['color'] == 'teal'
    assert client.get('/api/desk/workspace').get_json()['campaigns'][0]['color'] == 'teal'


def test_a_campaign_without_a_colour_has_no_colour_key(client):
    assert client.post('/api/desk/campaigns?shape=v1', json=_label()).status_code == 201
    assert 'color' not in _stored()
    client.patch('/api/desk/campaigns/camp-label-1?shape=v1', json={'plan': {'title': 'Renamed'}})
    assert 'color' not in _stored()


@pytest.mark.parametrize('bad', ['mauve', '#d6463c', 'Red', '', 3, ['red']])
def test_create_refuses_anything_outside_the_palette(client, bad):
    r = client.post('/api/desk/campaigns?shape=v1', json=_label(color=bad))
    assert r.status_code == 400, r.get_json()
    assert 'color must be one of' in r.get_json()['error']
    assert _stored() is None


@pytest.mark.parametrize('query', ['?shape=v1', ''])
def test_patch_changes_refuses_and_clears(client, query):
    client.post('/api/desk/campaigns?shape=v1', json=_label(color='teal'))
    url = '/api/desk/campaigns/camp-label-1' + query
    assert client.patch(url, json={'color': 'pink'}).status_code == 200
    assert _stored()['color'] == 'pink'
    r = client.patch(url, json={'color': 'url(javascript:1)', 'agenda': 'not applied'})
    assert r.status_code == 400, r.get_json()
    assert _stored()['color'] == 'pink'
    assert _stored()['agenda'] != 'not applied'
    assert client.patch(url, json={'color': None}).status_code == 200
    assert 'color' not in _stored()


def _luminance(value):
    channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def test_the_page_palette_is_the_same_ten_names_and_readable_on_both_themes():
    page = (PROJECT_ROOT / 'static/js/desk-v1-campaign-palette.js').read_text(encoding='utf-8')
    colours = re.findall(r"\['([a-z]+)', '[A-Za-z]+', '(#[0-9a-f]{6})'\]", page)
    assert tuple(name for name, _ in colours) == desk_campaign_color.NAMES
    assert len(colours) == 10
    css = (PROJECT_ROOT / 'static/css/app.css').read_text(encoding='utf-8')
    surfaces = re.findall(r'--(?:bg|surface|surface2):\s*(#[0-9a-fA-F]{6})', css)
    assert len(surfaces) >= 6, surfaces
    for name, value in colours:
        for surface in surfaces:
            a, b = _luminance(value), _luminance(surface.lower())
            ratio = (max(a, b) + 0.05) / (min(a, b) + 0.05)
            assert ratio >= 3, f'{name} {value} on {surface}: {ratio:.2f}'
