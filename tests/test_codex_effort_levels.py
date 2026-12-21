"""Codex levels above `high`: per model, and only when picked for Codex (2026-12-21).

Measured on codex 0.179.0: `xhigh` and `max` both answered, and a made-up level
got a 400 from the server. Which levels a model takes is in the CLI's own
catalog, `supported_reasoning_levels[].effort`. No provider is invoked here.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import mc.agent_runtime as rt
from mc import effort_origin, provider_preferences
from tests.test_revive_notify_carry import ar, _project

FULL = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent']


def _model(slug, levels):
    return {'slug': slug, 'display_name': slug, 'visibility': 'list', 'priority': 1,
            'supported_reasoning_levels': levels}


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    path = tmp_path / 'models_cache.json'
    path.write_text(json.dumps({'models': [
        _model('full', [{'effort': e} for e in FULL]),
        _model('to-xhigh', [{'effort': e} for e in ('low', 'medium', 'high', 'xhigh')]),
        _model('no-list', None),
        _model('broken', ['high', {'effort': 3}, {}]),
    ]}), encoding='utf-8')
    monkeypatch.setattr(rt.CodexRuntime, '_model_cache_path', staticmethod(lambda: path))
    return path


def _sent(**kw):
    cmd = rt.CodexRuntime().build_command(**kw)
    return [a.split('=', 1)[1].strip('"') for a in cmd if a.startswith('model_reasoning_effort=')]


# ── which level a model gets ────────────────────────────────────────────────

@pytest.mark.parametrize('level', ['low', 'medium', 'high', 'xhigh', 'max'])
@pytest.mark.parametrize('resume', ['', 'thr_1'])
def test_a_picked_level_the_model_lists_is_sent_unchanged(catalog, level, resume):
    assert _sent(model='full', effort=level, effort_for='codex', resume_id=resume) == [level]


@pytest.mark.parametrize('model,expected', [
    ('to-xhigh', 'xhigh'), ('no-list', 'high'), ('broken', 'high'), ('unknown', 'high'), ('', 'high')])
def test_a_level_the_model_lacks_becomes_the_highest_it_has(catalog, model, expected):
    assert _sent(model=model, effort='max', effort_for='codex') == [expected]


@pytest.mark.parametrize('effort_for', ['', 'claude'])
@pytest.mark.parametrize('level', ['xhigh', 'max'])
def test_a_level_not_picked_for_codex_stays_at_high(catalog, level, effort_for):
    assert _sent(model='full', effort=level, effort_for=effort_for) == ['high']


def test_no_catalog_is_low_medium_high(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.CodexRuntime, '_model_cache_path', staticmethod(lambda: tmp_path / 'none.json'))
    assert rt.CodexRuntime().model_efforts() == {}
    assert _sent(model='full', effort='max', effort_for='codex') == ['high']


@pytest.mark.parametrize('level', ['ultra', 'persistent', 'turbo'])
def test_ultra_persistent_and_unknown_are_never_offered_or_sent(catalog, level):
    assert rt.CodexRuntime().model_efforts() == {
        'full': ['low', 'medium', 'high', 'xhigh', 'max'],
        'to-xhigh': ['low', 'medium', 'high', 'xhigh']}
    assert _sent(model='full', effort=level, effort_for='codex') == []


def test_the_chat_says_so_once_per_outcome(catalog):
    session = {'requested_effort_for': 'codex'}
    codex = rt.CodexRuntime()
    codex._note_effort(session, 'max', 'to-xhigh')
    codex._note_effort(session, 'max', 'to-xhigh')
    assert [str(line) for line in session['log_lines']] == [
        "[codex] Effort 'max' runs as 'xhigh' here: to-xhigh is not listed as taking it."]
    codex._note_effort(session, 'max', 'full')
    assert len(session['log_lines']) == 1, 'an unchanged level needs no line'
    session['requested_effort_for'] = ''
    codex._note_effort(session, 'max', 'full')
    assert 'not picked for Codex' in str(session['log_lines'][-1])


# ── who picked it ───────────────────────────────────────────────────────────

def _agent(provider, effort):
    return {'engine': {'provider': provider, 'effort': effort}}


@pytest.mark.parametrize('kw,expected', [
    # An agent's own level: only when the agent is pinned to Codex.
    (dict(character=_agent('codex', 'max')), 'codex'),
    (dict(character=_agent('claude', 'max')), ''),
    (dict(character=_agent(None, 'max')), ''),
    # The request named the engine, or it did not.
    (dict(override='max', asked='codex'), 'codex'),
    (dict(override='max', asked=''), ''),
    (dict(override='max', asked='claude'), ''),
    # A resumed chat keeps its answer; one from before the field has none.
    (dict(prior={'requested_effort': 'max', 'requested_effort_for': 'codex'}), 'codex'),
    (dict(prior={'requested_effort': 'max'}), ''),
    (dict(prior={'requested_effort': 'max'}, override='max'), ''),
    (dict(prior={'requested_effort': 'max'}, override='max', asked='codex'), 'codex'),
    (dict(prior={'requested_effort': 'low', 'requested_effort_for': 'codex'}, override='max'), ''),
])
def test_picked_for(kw, expected):
    assert effort_origin.picked_for('codex', {}, {}, requested='max', **kw) == expected


def test_a_saved_preference_counts_only_when_saved_for_codex(catalog):
    picked = provider_preferences.patch_preferences({}, {'codex': {'effort': 'max'}})
    config = {'provider_defaults': picked}
    assert effort_origin.picked_for('codex', config, {}, requested='max') == 'codex'
    # The old all-provider setting, and one migrated from it without the mark.
    for old in ({'agent_effort': 'max'}, {'provider_defaults': {'codex': {'effort': 'max'}}}):
        assert effort_origin.picked_for('codex', old, {}, requested='max') == ''
    # Saving another level drops the mark.
    again = provider_preferences.patch_preferences(config, {'codex': {'effort': 'high'}})
    assert again['codex'] == {'effort': 'high'}


def test_a_preference_the_codex_catalog_does_not_know_is_refused(catalog):
    for level in ('ultra', 'turbo'):
        with pytest.raises(ValueError):
            provider_preferences.patch_preferences({}, {'codex': {'effort': level}})


def test_engine_of_model(catalog):
    assert effort_origin.engine_of_model('full') == 'codex'
    assert effort_origin.engine_of_model('claude-opus-5-5') == ''
    assert effort_origin.engine_of_model('') == ''


# ── through the real dispatch ───────────────────────────────────────────────

@pytest.fixture
def launch(ar, monkeypatch, tmp_path):
    from threading import RLock
    real = ar._agent_runtime.get_runtime
    fake = SimpleNamespace(build_command=lambda **kw: ['fake'], dispatch=lambda **kw: None)
    manager = SimpleNamespace(lock=RLock(), ensure_guardian=lambda: None, session_ids=set())
    monkeypatch.setattr(ar._agent_runtime, 'get_runtime',
                        lambda name: fake if name == 'codex' else real(name))
    monkeypatch.setattr(ar, 'get_manager', lambda _: manager)
    monkeypatch.setattr(ar, '_resolve_runtime_model', lambda *a: 'full')
    monkeypatch.setattr(ar, '_log_agent_dispatch_pending', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_log_agent_activity', lambda *a: None)

    def go(**kw):
        sid = ar._dispatch_via_runtime(_project(tmp_path), 'hello', provider_name='codex', **kw)
        return ar.agent_sessions[sid]
    return go


def test_an_agent_set_to_max_for_claude_lands_on_codex_unpicked(launch):
    session = launch(character_meta=_agent('claude', 'max'))
    assert (session['requested_effort'], session['requested_effort_for']) == ('max', '')


def test_a_level_asked_for_codex_is_marked(launch):
    session = launch(effort_override='max', effort_for='codex')
    assert (session['requested_effort'], session['requested_effort_for']) == ('max', 'codex')


def test_a_replayed_level_is_not_a_pick(launch):
    """Steward roles, workflows, schedules and a revival pass the level alone."""
    session = launch(effort_override='max', model_override='full')
    assert session['requested_effort_for'] == ''


@pytest.mark.parametrize('mark', ['codex', ''])
def test_a_revived_chat_keeps_what_it_had(ar, launch, monkeypatch, mark):
    monkeypatch.setattr(ar, '_load_agent_log', lambda *_a, **_kw: [dict(
        session_id='s1', provider='codex', provider_session_id='native1',
        requested_effort='max', requested_effort_for=mark)])
    session = launch(effort_override='max', resume_id='native1')
    assert session['requested_effort_for'] == mark


def test_the_mark_is_written_to_the_chat_log(ar, monkeypatch):
    saved = []
    monkeypatch.setattr(ar, '_update_agent_log', lambda _, mutate: mutate(saved))
    ar._log_agent_dispatch_pending(dict(project_id='p1', session_id='s1',
                                        requested_effort='max', requested_effort_for='codex'))
    assert saved[0]['requested_effort_for'] == 'codex'


@pytest.mark.parametrize('body,expected', [
    ({'provider': 'codex', 'effort': 'max'}, 'codex'),
    ({'model': 'full', 'effort': 'max'}, 'codex'),
    ({'effort': 'max'}, ''),
])
def test_the_dispatch_route_says_which_engine_was_named(ar, catalog, monkeypatch, body, expected):
    from flask import Flask
    seen = {}
    monkeypatch.setattr(ar, '_dispatch_agent_internal', lambda *a, **kw: seen.update(kw) or 's1')
    app = Flask(__name__)
    with app.test_request_context(json={'task': 'hi', 'incognito': True, **body}):
        ar.agent_dispatch.__wrapped__('p1')
    assert seen['effort_for'] == expected
