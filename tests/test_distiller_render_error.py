"""ML31 (MC-1179 pass 03, decided): a failed model call is not a refusal.

Each renderer swallows an exception from the model call and returns no body.
The caller counted that under `render_refuse:<kind>`, the same counter a real
`REFUSE` answer bumps, so loop health reported timeouts, quota errors and a
missing CLI as the model declining. Measured when the finding was written:
`render_refuse:preference` 1,540 with no way to tell the two apart.

Now a failed call is counted under `render_error:<kind>`, and loop health shows
that number on its own: next to the refusals, never inside them, never dropped.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mc import distiller


@pytest.fixture(autouse=True)
def _lessons_on(monkeypatch):
    monkeypatch.setattr(distiller, '_write_lessons', lambda: True)


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(distiller, '_data_root', tmp_path / 'projects')
    monkeypatch.setattr(distiller, '_skills_root', tmp_path / 'skills')
    monkeypatch.setattr(distiller, '_installed_skills_roots',
                        [tmp_path / 'installed'])
    monkeypatch.setattr(distiller, '_atomic_write_text',
                        lambda p, t: Path(p).write_text(t, encoding='utf-8'))
    monkeypatch.setattr(distiller, '_now_iso', lambda: '2026-12-24T00:00:00Z')
    monkeypatch.setattr(distiller, '_log', lambda *a, **k: None)
    monkeypatch.setattr(distiller, '_distiller_should_proceed',
                        lambda pid, ep: True)
    monkeypatch.setattr(distiller, '_provider_model', lambda provider: 'cheap')
    (tmp_path / 'projects').mkdir(parents=True, exist_ok=True)


def _candidate(kind):
    return {
        'kind': kind, 'exact': 'abcdef0123456789', 'coarse': 'c' * 16,
        'phrase': 'fix-route', 'recurrence_exact': 3, 'recurrence_coarse': 3,
        'scope_tag': 'project-specific', 'unattended': False,
        'evidence_signals': [{
            'sid': 's1', 'phrase': 'fix-route', 'summary': 'a summary',
            'problem': 'a problem', 'resolution': 'a resolution',
            'evidence_quote': 'a quote', 'question': 'a question',
            'paths_tried': ['a.py'], 'outcome': 'an outcome',
            'tools_used': ['Grep']}],
    }


def _counters(pid='p1'):
    return distiller._read_skill_stats(pid).get('counters', {}) or {}


@pytest.mark.parametrize('kind', ['skill', 'exploration', 'preference'])
def test_a_failed_model_call_is_counted_as_an_error_not_a_refusal(
        tmp_path, monkeypatch, kind):
    _setup(tmp_path, monkeypatch)

    def broken(*a, **k):
        raise RuntimeError('quota exhausted for today')

    monkeypatch.setattr(distiller, '_model_call', broken)
    distiller._generate_and_write_artifact('p1', {'id': 'p1'}, _candidate(kind))
    c = _counters()
    assert c.get(f'render_error:{kind}') == 1
    assert f'render_refuse:{kind}' not in c
    assert not (tmp_path / 'skills' / '_proposed').exists()


@pytest.mark.parametrize('kind', ['skill', 'exploration', 'preference'])
def test_a_real_refuse_answer_is_still_counted_as_a_refusal(
        tmp_path, monkeypatch, kind):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(distiller, '_model_call', lambda *a, **k: 'REFUSE')
    distiller._generate_and_write_artifact('p1', {'id': 'p1'}, _candidate(kind))
    c = _counters()
    assert c.get(f'render_refuse:{kind}') == 1
    assert f'render_error:{kind}' not in c


def test_an_empty_answer_is_still_a_refusal(tmp_path, monkeypatch):
    """The model returning nothing is the model's answer, not a transport
    failure: `_is_refusal('')` is True and that does not change."""
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(distiller, '_model_call', lambda *a, **k: '')
    distiller._generate_and_write_artifact(
        'p1', {'id': 'p1'}, _candidate('skill'))
    c = _counters()
    assert c.get('render_refuse:skill') == 1
    assert 'render_error:skill' not in c


def test_a_stubbed_renderer_returning_none_is_still_a_refusal(
        tmp_path, monkeypatch):
    """Only the renderer's own failed model call is an error. A bare
    `(None, Path())` from anywhere else keeps its old meaning."""
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(distiller, '_render_preference',
                        lambda pid, proj, cand: (None, Path()))
    distiller._generate_and_write_artifact(
        'p1', {'id': 'p1'}, _candidate('preference'))
    c = _counters()
    assert c.get('render_refuse:preference') == 1
    assert 'render_error:preference' not in c


# ── loop health: the errors have their own number ───────────────────────────

def _stats(tmp_path, counters):
    d = tmp_path / 'projects'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'p1_skill_stats.json').write_text(
        json.dumps({'counters': counters}), encoding='utf-8')


def test_loop_health_shows_render_errors_as_their_own_number(
        tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _stats(tmp_path, {'proposed:skill': 2, 'render_refuse:skill': 2,
                      'render_error:skill': 4})
    g = distiller.loop_health()['generation']['skill']
    assert g['render_errors'] == 4
    assert g['refused'] == 2
    # The refuse rate is refusals over the calls that got an answer.
    assert g['refuse_rate'] == 0.5
    assert g['render_error_rate'] == 0.5      # 4 of 8 attempts


def test_loop_health_reports_zero_errors_not_a_missing_key(
        tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _stats(tmp_path, {'proposed:skill': 1})
    for kind in distiller._ARTIFACT_KINDS:
        g = distiller.loop_health()['generation'][kind]
        assert g['render_errors'] == 0
    assert distiller.loop_health()['generation']['exploration'][
        'render_error_rate'] is None


def test_render_errors_raise_their_own_alert(tmp_path, monkeypatch):
    """The panel shows alerts only. Errors used to reach it inside the
    refuse-rate alert; taken out of that number they need a line of their own
    or they are gone from view."""
    _setup(tmp_path, monkeypatch)
    _stats(tmp_path, {'proposed:preference': 9, 'render_error:preference': 3})
    alerts = distiller.loop_health()['alerts']
    hit = [a for a in alerts if 'preference' in a and 'failed' in a]
    assert len(hit) == 1
    assert '3' in hit[0] and 'not refusals' in hit[0]
    assert not any('high refuse rate' in a for a in alerts)


def test_two_errors_do_not_alert(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _stats(tmp_path, {'proposed:preference': 9, 'render_error:preference': 2})
    assert not any('failed' in a for a in distiller.loop_health()['alerts'])


def test_errors_no_longer_feed_the_refuse_rate_alert(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    _stats(tmp_path, {'proposed:skill': 5, 'render_refuse:skill': 1,
                      'render_error:skill': 6})
    alerts = distiller.loop_health()['alerts']
    assert not any('high refuse rate for skill' in a for a in alerts)
    assert any('skill' in a and 'failed' in a for a in alerts)
