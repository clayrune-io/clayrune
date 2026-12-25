"""ML33 (MC-1179 pass 03, decided): promote does not replace a different skill.

`POST /api/distiller/promote` installed with `overwrite=True` under a name the
model chose. A proposal that happened to be named like a hand-written or
built-in skill replaced it, with no backup and nothing in the response to say
so.

Now the route overwrites only the artifact's own earlier install (the same
`extraction_fingerprint_exact`). Anything else is a 409 naming the skill that
is in the way, and nothing is installed. The person can then send
`replace_existing: true` to go ahead.

The flag is read AFTER the two caller checks the route already had (the
unattended-caller refusal and the retyped dashboard passcode), so an agent
that sends it is refused exactly as it was before the flag existed. The tests
at the bottom prove that against the real passcode guard.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from flask import Flask

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from mc import distiller  # noqa: E402
from mc.state import agent_sessions  # noqa: E402

FP = 'deadbeefdeadbeef'
OTHER_FP = '0123456789abcdef'
UI_HEADERS = {'Origin': 'http://localhost:5199'}
PASSCODE = 'unlock1234'
HAND_WRITTEN = (
    "---\nname: good-idea\ndescription: A skill a person wrote by hand\n"
    "---\n\nThe hand-written body that must survive.\n")


def _make_artifact(skills_root: Path, slug: str, fp: str = FP,
                   kind: str = 'skill', fname: str = 'SKILL.md') -> Path:
    d = skills_root / '_proposed' / 'global' / f"2026-06-05T00-00-00-aaaa-{slug}"
    d.mkdir(parents=True, exist_ok=True)
    (d / fname).write_text(
        "---\n"
        f"kind: {kind}\n"
        f"name: {slug}\n"
        f"extraction_fingerprint_exact: {fp}\n"
        "extraction_scope: cross-project\n"
        "created_at: 2026-06-05T00:00:00Z\n"
        "---\n\n"
        "# A real title\n\nSome real reusable procedure body content here.\n",
        encoding='utf-8')
    return d


def _install(global_dir: Path, name: str, text: str = HAND_WRITTEN) -> Path:
    d = global_dir / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'SKILL.md').write_text(text, encoding='utf-8')
    return d / 'SKILL.md'


def _promoted_before(fp: str) -> str:
    return ("---\nname: good-idea\ndescription: An earlier promote of this pattern\n"
            "provenance: distilled-promoted\n"
            f"extraction_fingerprint_exact: {fp}\n---\n\nThe earlier body.\n")


class _Ctx:
    client: Any
    skills_root: Path
    global_dir: Path


def _build(tmp_path, monkeypatch, *, real_passcode_guard: bool) -> _Ctx:
    distiller._skills_root = tmp_path / 'skills'
    distiller._data_root = tmp_path / 'projects'
    (tmp_path / 'projects').mkdir(parents=True, exist_ok=True)
    distiller._atomic_write_text = lambda p, t: Path(p).write_text(t, encoding='utf-8')
    distiller._now_iso = lambda: '2026-06-05T00:00:00Z'

    import mc.skills as _skills
    monkeypatch.setattr(_skills, 'GLOBAL_SKILLS_DIR', tmp_path / 'global_skills')

    from mc.blueprints import distiller_routes, local_auth
    agent_sessions.clear()
    if real_passcode_guard:
        monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
        local_auth._local_auth_set_passcode(PASSCODE)
        local_auth._LOCAL_AUTH_FAILS.clear()
    else:
        monkeypatch.setattr(distiller_routes, '_require_human_passcode',
                            lambda data: None)
    app = Flask(__name__)
    app.register_blueprint(distiller_routes.bp)
    c = _Ctx()
    c.client = app.test_client()
    c.skills_root = tmp_path / 'skills'
    c.global_dir = tmp_path / 'global_skills'
    return c


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    c = _build(tmp_path, monkeypatch, real_passcode_guard=False)
    yield c
    agent_sessions.clear()


@pytest.fixture()
def guarded(tmp_path, monkeypatch):
    c = _build(tmp_path, monkeypatch, real_passcode_guard=True)
    yield c
    agent_sessions.clear()
    from mc.blueprints import local_auth
    local_auth._LOCAL_AUTH_FAILS.clear()


def _post(c, d, **extra):
    return c.client.post('/api/distiller/promote',
                         json={'directory': str(d), 'scope': 'global', **extra},
                         headers=UI_HEADERS)


# ── the 409 ─────────────────────────────────────────────────────────────────

def test_promote_onto_a_different_skill_is_a_409_and_installs_nothing(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea')
    res = _post(ctx, d)
    assert res.status_code == 409, res.get_data(as_text=True)
    body = res.get_json()
    assert body['ok'] is False
    assert body['conflict'] == 'existing_skill'
    assert body['existing']['name'] == 'good-idea'
    assert body['existing']['scope'] == 'global'
    assert 'good-idea' in body['error'] and 'global' in body['error']
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN
    assert d.exists(), 'the proposal stays in the queue'
    assert not (ctx.skills_root / '_promoted').exists()


def test_a_different_fingerprint_is_a_different_skill(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea', _promoted_before(OTHER_FP))
    assert _post(ctx, d).status_code == 409
    assert f.read_text(encoding='utf-8') == _promoted_before(OTHER_FP)


def test_two_empty_fingerprints_are_not_a_match(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea', fp='')
    f = _install(ctx.global_dir, 'good-idea')
    assert _post(ctx, d).status_code == 409
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN


def test_the_artifacts_own_earlier_install_is_overwritten_without_asking(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea', _promoted_before(FP))
    res = _post(ctx, d)
    assert res.status_code == 200, res.get_data(as_text=True)
    assert 'Some real reusable procedure body' in f.read_text(encoding='utf-8')
    assert not d.exists()


def test_a_free_name_promotes_as_before(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    res = _post(ctx, d)
    assert res.status_code == 200, res.get_data(as_text=True)
    assert (ctx.global_dir / 'good-idea' / 'SKILL.md').is_file()


# ── the human's yes ─────────────────────────────────────────────────────────

def test_replace_existing_true_goes_ahead(ctx):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea')
    res = _post(ctx, d, replace_existing=True)
    assert res.status_code == 200, res.get_data(as_text=True)
    assert 'Some real reusable procedure body' in f.read_text(encoding='utf-8')
    assert not d.exists()


@pytest.mark.parametrize('flag', ['true', 'yes', 1, 'on', [True], {'a': 1}])
def test_only_a_real_true_counts(ctx, flag):
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea')
    assert _post(ctx, d, replace_existing=flag).status_code == 409
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN


def test_a_yes_for_one_name_does_not_replace_another(ctx):
    """The UI sends back the name its confirm showed. If the skill now in the
    way is a different one, the person has not agreed to lose it."""
    d = _make_artifact(ctx.skills_root, 'good-idea')
    f = _install(ctx.global_dir, 'good-idea')
    res = _post(ctx, d, replace_existing=True, replace_name='some-other-skill')
    assert res.status_code == 409
    assert res.get_json()['existing']['name'] == 'good-idea'
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN
    assert _post(ctx, d, replace_existing=True,
                 replace_name='good-idea').status_code == 200


def _reframe_setup(ctx, monkeypatch, name='good-idea'):
    d = _make_artifact(ctx.skills_root, 'why-it-broke', kind='exploration',
                       fname='EXPLORATION.md')
    monkeypatch.setattr(
        distiller, 'reframe_exploration_to_skill',
        lambda directory: {'name': name,
                           'description': 'TRIGGER when the thing breaks',
                           'body': 'Recognise it, then do the procedure.'})
    return d


def test_a_reframe_needs_the_name_with_the_yes(ctx, monkeypatch):
    """A reframe asks the model for the name on every call, so the second call
    can land on a different skill than the one the confirm named. A bare yes
    is not enough there."""
    d = _reframe_setup(ctx, monkeypatch)
    f = _install(ctx.global_dir, 'good-idea')
    first = _post(ctx, d, reframe=True)
    assert first.status_code == 409
    assert first.get_json()['existing']['name'] == 'good-idea'
    assert _post(ctx, d, reframe=True, replace_existing=True).status_code == 409
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN
    ok = _post(ctx, d, reframe=True, replace_existing=True,
               replace_name='good-idea')
    assert ok.status_code == 200, ok.get_data(as_text=True)
    assert 'Recognise it' in f.read_text(encoding='utf-8')


def test_a_skill_that_appears_during_the_write_is_a_409_not_a_500(
        ctx, monkeypatch):
    import mc.skills as _skills
    d = _make_artifact(ctx.skills_root, 'good-idea')

    def raced(**kw):
        assert kw['overwrite'] is False
        raise FileExistsError('skill good-idea already exists in global')

    monkeypatch.setattr(_skills, 'write_skill', raced)
    res = _post(ctx, d)
    assert res.status_code == 409
    assert res.get_json()['conflict'] == 'existing_skill'
    assert d.exists()


# ── an agent cannot send the flag ───────────────────────────────────────────

def test_an_unattended_caller_sending_the_flag_is_refused_first(guarded):
    d = _make_artifact(guarded.skills_root, 'good-idea')
    f = _install(guarded.global_dir, 'good-idea')
    agent_sessions['steward-1'] = {'status': 'running',
                                   'trigger_type': 'steward_cycle',
                                   'project_id': None}
    # No Origin header: the route sees the running unattended session.
    res = guarded.client.post('/api/distiller/promote', json={
        'directory': str(d), 'scope': 'global', 'replace_existing': True,
        'replace_name': 'good-idea', 'passcode': PASSCODE})
    assert res.status_code == 403
    assert 'needs a human' in res.get_json()['error']
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN
    assert d.exists()


@pytest.mark.parametrize('passcode', [None, '', 'nope-wrong-code'])
def test_a_forged_browser_origin_with_the_flag_still_needs_the_passcode(
        guarded, passcode):
    """`is_unattended_caller()` reads a browser Origin as a person, and any
    agent can send one with curl. The passcode check behind it is what stops
    that caller, and it runs before the flag is looked at."""
    d = _make_artifact(guarded.skills_root, 'good-idea')
    f = _install(guarded.global_dir, 'good-idea')
    extra = {} if passcode is None else {'passcode': passcode}
    res = _post(guarded, d, replace_existing=True, replace_name='good-idea',
                **extra)
    assert res.status_code == 403
    assert res.get_json()['error'] == 'bad_passcode'
    assert f.read_text(encoding='utf-8') == HAND_WRITTEN
    assert d.exists()


def test_the_person_with_the_passcode_can_replace(guarded):
    d = _make_artifact(guarded.skills_root, 'good-idea')
    f = _install(guarded.global_dir, 'good-idea')
    assert _post(guarded, d, passcode=PASSCODE).status_code == 409
    res = _post(guarded, d, passcode=PASSCODE, replace_existing=True,
                replace_name='good-idea')
    assert res.status_code == 200, res.get_data(as_text=True)
    assert 'Some real reusable procedure body' in f.read_text(encoding='utf-8')


# ── the name comes from the frontmatter only ────────────────────────────────

def test_name_is_read_from_the_frontmatter():
    out = "---\nname: Fix The Route\ndescription: x\n---\n\n# Body\n"
    assert distiller._extract_name_from_frontmatter(out) == 'fix-the-route'


def test_name_in_the_body_is_not_a_name():
    out = ("---\ndescription: no name given here\n---\n\n# Body\n\n"
           "Set these fields:\nname: mc-steward\n")
    assert distiller._extract_name_from_frontmatter(out) is None
    assert distiller._extract_name_from_frontmatter(
        "# A skill with no frontmatter\n\nname: frontend-design\n") is None


def test_name_inside_a_wrapping_code_fence_is_still_frontmatter():
    out = "```markdown\n---\nname: fenced-skill\ndescription: x\n---\n\nbody\n```"
    assert distiller._extract_name_from_frontmatter(out) == 'fenced-skill'


def test_an_unfenced_header_at_the_very_top_is_frontmatter():
    """The model sometimes drops the `---` lines; `_split_frontmatter` has
    read that header as frontmatter since 2026-08-15."""
    out = "name: bare-header\ndescription: something long enough\n\n# Body\n"
    assert distiller._extract_name_from_frontmatter(out) == 'bare-header'


def test_no_text_no_name():
    assert distiller._extract_name_from_frontmatter('') is None
    assert distiller._extract_name_from_frontmatter(
        "---\nname:\ndescription: x\n---\n\nbody\n") is None
