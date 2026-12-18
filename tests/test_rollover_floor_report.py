"""Fresh floors per character from the rollover log, and their GET route (MC-1178)."""
import json

from flask import Flask

from mc import midturn_rollover
from mc.blueprints.rollover_limit_routes import bp
from mc.rollover_floor_report import recent_floors
from mc.rollover_threshold import MIN_THRESHOLD


def _row(floor, ts, character: str | None = 'global:dave'):
    return json.dumps({'character': character, 'fresh_floor_tokens': floor, 'ts': ts})


def _write(directory, name, lines):
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(''.join(line + '\n' for line in lines), encoding='utf-8')


def test_missing_log_directory_reports_nothing(tmp_path):
    assert recent_floors(tmp_path / 'absent') == {}


def test_malformed_and_floorless_lines_are_skipped(tmp_path):
    _write(tmp_path, 'a.jsonl', [
        '{not json', '[1, 2]', '',
        _row(None, '2026-12-01T00:00:00Z'), _row(True, '2026-12-01T00:00:01Z'),
        _row('80000', '2026-12-01T00:00:02Z'), _row(90_000, '2026-12-01T00:00:03Z', None),
        _row(70_000, '2026-12-01T00:00:04Z'),
    ])
    assert recent_floors(tmp_path) == {'global:dave': {
        'low': 70_000, 'high': 70_000, 'count': 1, 'latest_ts': '2026-12-01T00:00:04Z'}}


def test_several_floors_across_projects_keep_only_the_recent_ones(tmp_path):
    _write(tmp_path, 'a.jsonl', [_row(200_000, '2026-11-01T00:00:00Z'),
                                 _row(85_000, '2026-12-03T00:00:00Z')])
    _write(tmp_path, 'b.jsonl', [_row(60_000, '2026-12-02T00:00:00Z'),
                                 _row(75_000, '2026-12-04T00:00:00Z', 'global:builder')])
    report = recent_floors(tmp_path, per_character=2)
    assert report['global:dave'] == {
        'low': 60_000, 'high': 85_000, 'count': 2, 'latest_ts': '2026-12-03T00:00:00Z'}
    assert report['global:builder']['high'] == 75_000


def test_unknown_character_is_absent(tmp_path):
    _write(tmp_path, 'a.jsonl', [_row(85_000, '2026-12-03T00:00:00Z')])
    assert 'global:nobody' not in recent_floors(tmp_path)


def test_only_the_tail_of_a_log_is_read(tmp_path):
    old, new = _row(200_000, '2026-12-09T00:00:00Z'), _row(61_000, '2026-12-01T00:00:00Z')
    directory = tmp_path
    (directory / 'a.jsonl').write_bytes(f'{old}\n{new}\n'.encode())
    # A window that opens exactly on a line keeps it; one byte less drops it.
    size = len(new) + 1
    assert recent_floors(directory, tail_bytes=size)['global:dave']['high'] == 61_000
    assert recent_floors(directory, tail_bytes=size)['global:dave']['count'] == 1
    assert recent_floors(directory, tail_bytes=size - 1) == {}


def test_route_serves_the_floors_and_the_resolver_minimum(tmp_path, monkeypatch):
    _write(tmp_path, 'a.jsonl', [_row(85_000, '2026-12-03T00:00:00Z')])
    monkeypatch.setattr(midturn_rollover, '_log_dir', lambda: tmp_path)
    app = Flask(__name__)
    app.register_blueprint(bp)
    response = app.test_client().get('/api/rollover/character-floors')
    assert response.status_code == 200
    assert response.get_json() == {'min_threshold': MIN_THRESHOLD, 'floors': {
        'global:dave': {'low': 85_000, 'high': 85_000, 'count': 1,
                        'latest_ts': '2026-12-03T00:00:00Z'}}}
