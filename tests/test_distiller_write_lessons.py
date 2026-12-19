"""`distiller_write_lessons` (docs/LEARNING_PLAN_2026-12.md step 1).

Off by default: explorations are still extracted and written, while topics and
preferences are neither asked for, stored, rendered nor alarmed about.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

from mc import distiller

KEY = 'distiller_write_lessons'

EXTRACTED = {
    'scope_tag': 'project-specific',
    'signals': {
        'topics': [{'phrase': 'diagnose-alert', 'problem': 'p', 'resolution': 'r'}],
        'preferences': [{'phrase': 'diagnose-alert', 'summary': 'Keep sticky settings on',
                         'evidence_quote': 'sticky should default on'}],
        'explorations': [{'phrase': 'diagnose-alert', 'question': 'Why did the alert fire?',
                          'paths_tried': ['read the log'], 'outcome': 'a stale lock',
                          'tools_used': ['Grep']}],
    },
}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Drive one session-end extraction with a stubbed model. Returns
    (model instructions sent, artifact file names written, stats)."""
    def go(lessons: bool):
        calls = []

        def model(provider, name, instruction, body, **kw):
            calls.append(instruction)
            if 'extraction model' in instruction:
                return json.dumps(EXTRACTED)
            return '# A rule\n\nCheck the lock before restarting the worker.\n'

        transcript = tmp_path / 'session.jsonl'
        transcript.write_text('x', encoding='utf-8')
        (tmp_path / 'projects').mkdir(exist_ok=True)
        project = {'id': 'p1', 'distiller_mode': 'proposed'}
        for name, value in {
            '_data_root': tmp_path / 'projects',
            '_skills_root': tmp_path / 'skills',
            '_atomic_write_text': lambda p, t: Path(p).write_text(t, encoding='utf-8'),
            '_scribe_render_transcript': lambda p: 'the agent looked at the alert. ' * 20,
            '_text_transform': model,
            '_load_project': lambda pid: project,
            '_load_agent_log': None,
            '_now_iso': lambda: '2026-12-18T00:00:00Z',
            '_config_get': lambda k, d=None: lessons if k == KEY else d,
            '_log': lambda *a, **k: None,
            '_installed_skills_roots': [],
        }.items():
            monkeypatch.setattr(distiller, name, value)
        distiller._do_extract_aggregate('p1', project, 'sid-1', str(transcript),
                                        provider='claude')
        written = sorted(f.name for f in (tmp_path / 'skills').rglob('*.md'))
        return calls, written, distiller._read_skill_stats('p1')
    return go


def test_off_is_the_default_everywhere():
    assert distiller._DEFAULTS_GLOBAL[KEY] is False
    assert importlib.import_module('server').CONFIG[KEY] is False
    from mc.blueprints import settings_routes
    assert KEY in settings_routes._CONFIG_EDITABLE_KEYS


def test_only_a_real_true_turns_lessons_on(monkeypatch):
    for value, expected in ((True, True), ('true', False), ('false', False), (1, False)):
        monkeypatch.setattr(distiller, '_config_get', lambda k, d=None: value)
        assert distiller._write_lessons() is expected, value


def test_off_makes_explorations_and_nothing_else(run):
    calls, written, stats = run(lessons=False)
    assert written == ['EXPLORATION.md']
    # One extraction call and one exploration render; nothing for the rest.
    assert len(calls) == 2
    assert '"explorations"' in calls[0]
    assert '"topics"' not in calls[0] and '"preferences"' not in calls[0]
    assert [s['kind'] for s in stats['signals']] == ['exploration']


def test_on_still_makes_preferences(run):
    calls, written, stats = run(lessons=True)
    assert written == ['EXPLORATION.md', 'PREFERENCE.md']
    assert len(calls) == 3
    assert '"topics"' in calls[0] and '"preferences"' in calls[0]
    assert sorted(s['kind'] for s in stats['signals']) == ['exploration', 'preference', 'topic']


@pytest.mark.parametrize('kind', ['skill', 'preference'])
def test_off_spends_no_render_call(run, monkeypatch, kind):
    run(lessons=False)
    monkeypatch.setattr(distiller, f'_render_{kind}',
                        lambda *a, **k: pytest.fail('rendered with lessons off'))
    distiller._generate_and_write_artifact(
        'p1', {'id': 'p1'}, {'kind': kind, 'exact': 'a' * 16}, provider='claude')


@pytest.mark.parametrize('lessons', [False, True])
def test_an_unfed_queue_raises_no_alarm_when_off(tmp_path, monkeypatch, lessons):
    monkeypatch.setattr(distiller, '_data_root', tmp_path)
    monkeypatch.setattr(distiller, '_config_get', lambda k, d=None: lessons if k == KEY else d)
    monkeypatch.setattr(distiller, 'list_proposed', lambda: [
        {'kind': 'preference', 'scope': 'p1'}] * 12)
    (tmp_path / 'p1_skill_stats.json').write_text(json.dumps({'counters': {
        'proposed:exploration': 5, 'render_refuse:preference': 4}}), encoding='utf-8')
    alerts = ' | '.join(distiller.loop_health()['alerts'])
    for text in ('flatlined', 'high refuse rate for preference', 'promotion backlog'):
        assert (text in alerts) is lessons, (text, alerts)
