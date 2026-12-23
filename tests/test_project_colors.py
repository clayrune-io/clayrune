from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

import pytest

from mc import project_colors
from mc.blueprints import project_routes as projects
from mc.ui_field_validation import validate_project_fields


@pytest.fixture
def records(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'DATA_DIR', tmp_path)
    return tmp_path


def _create(pid, **fields):
    projects.save_project(pid, {'id': pid, 'name': pid, **fields})
    return projects.load_project(pid)['modal_color']


def test_creation_uses_least_used_color(records):
    first = _create('first')
    _create('matching', modal_color=first)
    second = _create('second')
    assert first != second
    for i in range(len(project_colors._PALETTE) - 2):
        pick = _create(f'additional_{i}')
        assert validate_project_fields('sample', {'modal_color': pick}) is None
    picks = [row['modal_color']['color'] for row in projects.load_projects()]
    assert len(set(picks)) == len(project_colors._PALETTE) == 13
    assert 'var(--accent)' not in picks
    assert 'var(--red-text)' not in picks
    assert _create('next') == second


def test_concurrent_creation_uses_distinct_colors(records):
    with ThreadPoolExecutor(max_workers=4) as pool:
        picks = list(pool.map(_create, ['north', 'south', 'east', 'west']))
    assert len({pick['color'] for pick in picks}) == 4


def test_saved_color_survives_removal_creation_and_reorder(records):
    _create('first')
    pick = _create('second', display_order=1)
    (records / 'first.json').unlink()
    _create('third', display_order=2)
    row = projects.load_project('second')
    row['display_order'] = 0
    projects.save_project('second', row)
    project_colors.backfill(projects.load_projects)
    assert projects.load_project('second')['modal_color'] == pick


def test_backfill_preserves_picks_fields_and_reserved_records(records):
    choice = {'color': '#ed34c2', 'bg': 'var(--red-dim)'}
    fields = {
        'id': 'legacy', 'name': 'Legacy', 'modal_color': None, 'last_updated': '2021-02-03',
        'backlog': [{'id': 'one', 'text': 'Preserve me'}], 'extra': {'keep': True},
    }
    (records / 'legacy.json').write_text(json.dumps(fields), encoding='utf-8')
    assert _create('chosen', modal_color=choice) == choice
    for pid in ('_ideas', '_incognito'):
        projects.save_project(pid, {'id': pid})
    project_colors.backfill(projects.load_projects)
    raw = json.loads((records / 'legacy.json').read_text(encoding='utf-8'))
    assert raw['modal_color']['color']
    assert raw == {**fields, 'modal_color': raw['modal_color']}
    assert projects.load_project('chosen')['modal_color'] == choice
    for pid in ('_ideas', '_incognito'):
        assert 'modal_color' not in projects.load_project(pid)


def test_backfill_does_not_write_twice(records, monkeypatch):
    (records / 'legacy.json').write_text('{"id":"legacy"}', encoding='utf-8')
    project_colors.backfill(projects.load_projects)
    with monkeypatch.context() as patch:
        def unexpected_save(*args):
            pytest.fail('the second pass attempted a write')
        patch.setattr(projects, 'save_project', unexpected_save)
        project_colors.backfill(projects.load_projects)


def test_backfill_preserves_color_picked_after_scan(records):
    (records / 'legacy.json').write_text('{"id":"legacy"}', encoding='utf-8')
    choice = {'color': 'var(--accent)', 'bg': 'var(--accent-dim)'}

    def load_snapshot():
        stale = projects.load_projects()
        row = projects.load_project('legacy')
        row['modal_color'] = choice
        projects.save_project('legacy', row)
        return stale

    project_colors.backfill(load_snapshot)
    assert projects.load_project('legacy')['modal_color'] == choice


def test_appearance_offers_the_same_auto_colors():
    module = Path(__file__).resolve().parents[1] / 'static/js/project-chat-identity.js'
    pairs = re.findall(r"\['[^']+', '([a-z0-9-]+)', '([a-z0-9-]+)'\]", module.read_text(encoding='utf-8'))
    assert pairs == [*project_colors._PALETTE, ('accent', 'accent-dim')]
