"""Request-level tests for the agent-characters family
(mc/blueprints/character_routes.py + mc/characters.py) — Prompt Builder
Phase 1 (docs/PROMPT_BUILDER_DESIGN.md §5.2).

Determinism: GLOBAL_AGENTS_DIR is repointed at tmp_path (never the real
~/.claude/agents), and load_project is patched on BOTH blueprint modules —
character_routes binds its own copy via wire(), while the shared
_resolve_project_path_or_400 helper reads skills_routes' module global.
"""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

LAN = {'REMOTE_ADDR': '192.168.1.50'}


@pytest.fixture(autouse=True)
def _model_calls_use_the_test_double(monkeypatch):
    """Character generation runs through agent_runtime.run_text_transform.
    These tests set `cr._scribe_call` as their model double; route the seam
    to it so no test can reach a real CLI (before this, a test that set the
    old double got a live Claude answer instead)."""
    from mc.blueprints import character_routes as cr
    monkeypatch.setattr(cr, '_scribe_call', None, raising=False)

    def transform(provider, *, prompt, model='', stdin_text=None, **kw):
        fn = getattr(cr, '_scribe_call', None)
        if fn is None:
            raise AssertionError('model call without a test double')
        return fn(model, prompt, stdin_text or '')

    monkeypatch.setattr(cr._agent_runtime, 'run_text_transform', transform)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import server
    from mc import characters as ch
    from mc.blueprints import character_routes as cr
    from mc.blueprints import local_auth as la
    from mc.blueprints import skills_routes as sr

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')

    global_dir = tmp_path / 'agents-global'
    monkeypatch.setattr(ch, 'GLOBAL_AGENTS_DIR', global_dir)

    proj_path = tmp_path / 'proj'
    proj_path.mkdir()
    proj = {'id': 'tchar', 'name': 'Char Test', 'project_path': str(proj_path)}
    pathless = {'id': 'nopath', 'name': 'No Path'}

    def _load(pid):
        return {'tchar': proj, 'nopath': pathless}.get(pid)

    monkeypatch.setattr(cr, 'load_project', _load)
    monkeypatch.setattr(cr, 'load_projects', lambda: [proj, pathless])
    monkeypatch.setattr(sr, 'load_project', _load)

    # MC-995: character mutations also require the retyped dashboard
    # passcode (_require_human_passcode, shared with secrets_routes) on top
    # of the Origin check below. This file's ~50 tests exercise character
    # CRUD/generation logic, not the passcode gate itself — bypass it here
    # and exercise the real gate (missing/wrong/correct passcode, per route)
    # in tests/test_human_proof_guard.py instead.
    monkeypatch.setattr(cr, '_require_human_passcode', lambda data: None)

    server.app.config['TESTING'] = True
    c = server.app.test_client()
    # Character mutations are human-only (the SPA's fetch carries Origin, an
    # agent's curl does not); these tests act as the browser.
    c.environ_base['HTTP_ORIGIN'] = 'http://localhost:5199'
    c.global_dir = global_dir          # type: ignore[attr-defined]
    c.proj_agents = proj_path / '.claude' / 'agents'  # type: ignore[attr-defined]
    return c


def _payload(**over):
    base = {
        'name': 'code-reviewer',
        'description': 'Use for strict review of diffs before merge.',
        'body': 'You are a strict senior code reviewer. Be terse.',
        'scope': 'project',
        'project_id': 'tchar',
    }
    base.update(over)
    return base


class TestCreate:
    def test_project_scope_writes_standard_subagent_file(self, client):
        r = client.post('/api/characters', json=_payload())
        assert r.status_code == 201
        rec = r.get_json()
        assert rec['name'] == 'code-reviewer' and rec['scope'] == 'project'

        f = client.proj_agents / 'code-reviewer.md'
        text = f.read_text(encoding='utf-8')
        # Standard Claude Code subagent shape: frontmatter then body.
        assert text.startswith('---\nname: code-reviewer\n')
        assert 'description: ' in text
        assert text.rstrip().endswith('Be terse.')

    def test_global_scope(self, client):
        r = client.post('/api/characters', json=_payload(scope='global'))
        assert r.status_code == 201
        assert (client.global_dir / 'code-reviewer.md').is_file()

    def test_agent_name_and_avatar_are_stored_at_creation(self, client):
        """MC-871 defect B: the create route accepted `avatar` in the POST
        body but silently dropped `agent_name` — a hire could arrive with a
        face but never a name, no matter what the save panel sent."""
        r = client.post('/api/characters',
                        json=_payload(agent_name='Vector', avatar='fig:courier'))
        assert r.status_code == 201
        rec = r.get_json()
        assert rec['agent_name'] == 'Vector'
        assert rec['avatar'] == 'fig:courier'

    @pytest.mark.parametrize('over,frag', [
        ({'name': 'Bad Name!'}, 'kebab-case'),
        ({'description': '  '}, 'description is required'),
        ({'body': ''}, 'body is required'),
        ({'body': 'x' * (6 * 1024 + 1)}, 'too large'),
        ({'scope': 'archive'}, 'scope must be'),
    ])
    def test_validation_400(self, client, over, frag):
        r = client.post('/api/characters', json=_payload(**over))
        assert r.status_code == 400
        assert frag in r.get_json()['error']

    def test_project_scope_requires_project(self, client):
        r = client.post('/api/characters', json=_payload(project_id=None))
        assert r.status_code == 400
        r = client.post('/api/characters', json=_payload(project_id='nopath'))
        assert r.status_code == 400
        assert 'project_path' in r.get_json()['error']

    def test_collision_409_then_overwrite(self, client):
        assert client.post('/api/characters', json=_payload()).status_code == 201
        r = client.post('/api/characters', json=_payload(body='v2'))
        assert r.status_code == 409
        r = client.post('/api/characters', json=_payload(body='v2', overwrite=True))
        assert r.status_code == 201
        text = (client.proj_agents / 'code-reviewer.md').read_text(encoding='utf-8')
        assert text.rstrip().endswith('v2')

    def test_lan_without_passcode_401(self, client):
        r = client.post('/api/characters', json=_payload(),
                        environ_overrides=LAN)
        assert r.status_code == 401


class TestListReadUpdateDelete:
    def test_roundtrip(self, client):
        client.post('/api/characters', json=_payload())

        r = client.get('/api/characters?project_id=tchar')
        names = [c['name'] for c in r.get_json()]
        assert 'code-reviewer' in names

        r = client.get('/api/characters/project/code-reviewer?project_id=tchar')
        rec = r.get_json()
        assert rec['body'].startswith('You are a strict senior code reviewer')

        r = client.put('/api/characters/project/code-reviewer',
                       json={'project_id': 'tchar', 'description': 'Updated desc.'})
        assert r.status_code == 200
        assert r.get_json()['description'] == 'Updated desc.'
        # Body untouched by a description-only PUT.
        r = client.get('/api/characters/project/code-reviewer?project_id=tchar')
        assert 'senior code reviewer' in r.get_json()['body']

        r = client.delete('/api/characters/project/code-reviewer?project_id=tchar')
        assert r.status_code == 200
        assert not (client.proj_agents / 'code-reviewer.md').exists()
        r = client.get('/api/characters/project/code-reviewer?project_id=tchar')
        assert r.status_code == 404

    def test_project_shadows_global_in_list(self, client):
        client.post('/api/characters', json=_payload(scope='global'))
        client.post('/api/characters', json=_payload())
        items = client.get('/api/characters?project_id=tchar').get_json()
        by_scope = {c['scope']: c for c in items if c['name'] == 'code-reviewer'}
        assert by_scope['global'].get('shadowed_by_project') is True
        assert 'shadowed_by_project' not in by_scope['project']

    def test_nested_community_file_found_and_deleted(self, client):
        # Imported packs may nest files in subfolders; CC scans recursively
        # and so do we (lookup by file stem).
        nested = client.global_dir / 'review' / 'security-auditor.md'
        nested.parent.mkdir(parents=True)
        nested.write_text('---\nname: security-auditor\ndescription: audits\n---\nYou audit.\n',
                          encoding='utf-8')
        r = client.get('/api/characters/global/security-auditor')
        assert r.status_code == 200
        assert r.get_json()['body'].strip() == 'You audit.'
        assert client.delete('/api/characters/global/security-auditor').status_code == 200
        assert not nested.exists()

    def test_q_filter(self, client):
        client.post('/api/characters', json=_payload(scope='global'))
        client.post('/api/characters', json=_payload(
            scope='global', name='docs-writer',
            description='Use for documentation work.'))
        items = client.get('/api/characters?q=documentation').get_json()
        assert [c['name'] for c in items] == ['docs-writer']


# ── Engine pins (agent types Phase 1, docs/AGENT_TYPES_DESIGN.md §3) ─────────
#
# A character may pin provider / model / effort so the TYPE carries its engine
# ("Fable writes PRDs") instead of inheriting whatever the project is set to.
# All three keys are optional and absent means "exactly as before", which is
# what makes this a no-migration change for characters already on disk.

def _mk(client, name='prd-writer', **engine):
    body = {'name': name, 'scope': 'project', 'project_id': 'tchar',
            'description': 'writes PRDs', 'body': 'You write PRDs.',
            'overwrite': True, **engine}
    return client.post('/api/characters', json=body)


def _read(client, name='prd-writer'):
    return client.get(f'/api/characters/project/{name}?project_id=tchar').get_json()


def test_engine_pins_round_trip(client):
    r = _mk(client, provider='claude', model='claude-fable-5', effort='high')
    assert r.status_code == 201
    assert _read(client)['engine'] == {'provider': 'claude',
                                       'model': 'claude-fable-5',
                                       'effort': 'high'}


def test_no_engine_keys_means_no_engine(client):
    assert _mk(client, name='plain').status_code == 201
    assert 'engine' not in _read(client, 'plain')


def test_unknown_provider_is_refused_not_silently_defaulted(client):
    """A character pinned to a provider that isn't registered would spawn on
    whatever the project default happens to be — running on the wrong engine
    while claiming otherwise. Refuse the save instead."""
    r = _mk(client, provider='grok')
    assert r.status_code == 400
    assert 'unknown provider' in r.get_json()['error']


def test_invalid_effort_is_refused(client):
    r = _mk(client, effort='ludicrous')
    assert r.status_code == 400
    assert 'effort must be one of' in r.get_json()['error']


def test_put_omitting_engine_keys_leaves_them_alone(client):
    """The editor sends all three every time, but other callers (and Claydo's
    save path) don't — an omitted key must not silently clear a pin."""
    _mk(client, model='claude-fable-5', effort='high')
    r = client.put('/api/characters/project/prd-writer',
                   json={'project_id': 'tchar', 'description': 'still writes PRDs'})
    assert r.status_code == 200
    assert _read(client)['engine'] == {'model': 'claude-fable-5', 'effort': 'high'}


def test_put_with_an_empty_value_clears_that_pin(client):
    """Absent and empty have to mean different things, or a pin set once could
    never be removed from the editor."""
    _mk(client, model='claude-fable-5', effort='high')
    r = client.put('/api/characters/project/prd-writer',
                   json={'project_id': 'tchar', 'model': ''})
    assert r.status_code == 200
    assert _read(client)['engine'] == {'effort': 'high'}


def test_provider_is_normalised_to_lower_case(client):
    assert _mk(client, provider='Claude').status_code == 201
    assert _read(client)['engine']['provider'] == 'claude'


def test_engine_survives_an_unrelated_body_edit(client):
    _mk(client, model='claude-fable-5')
    client.put('/api/characters/project/prd-writer',
               json={'project_id': 'tchar', 'body': 'Rewritten instructions.'})
    rec = _read(client)
    assert rec['engine'] == {'model': 'claude-fable-5'}
    assert 'Rewritten' in rec['body']


# ── Self-chosen names (Ron, 2026-08-22) ──────────────────────────────────────
#
# `name` is the file stem (an identifier). `agent_name` is what the agent calls
# ITSELF, and the agent picks it — POST .../name with no body asks the model.
# The two are separate keys because they answer different questions: the picker
# needs a browsable role, the chat header needs whoever is speaking.

def test_agent_name_round_trips_and_leads_the_record(client):
    _mk(client, name='reviewer')
    r = client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar', 'agent_name': 'Vector'})
    assert r.status_code == 200
    assert _read(client, 'reviewer')['agent_name'] == 'Vector'


def test_model_chosen_name_is_cleaned_before_it_is_stored(client):
    """Asked for one word, a model very often answers with one in quotes. A
    pill reading '"Vector"' looks like a bug, so strip before persisting."""
    from mc.blueprints import character_routes as cr
    _mk(client, name='reviewer')
    cr._scribe_call = lambda *a, **k: '  \u201cVector\u201d.  '
    r = client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar'})
    assert r.status_code == 200 and r.get_json()['agent_name'] == 'Vector'


def test_a_sentence_is_refused_rather_than_truncated(client):
    """Pilling a fragment of 'I would suggest the name Vector' is worse than
    leaving the type on its file name — so fail loudly and keep the old one."""
    from mc.blueprints import character_routes as cr
    _mk(client, name='reviewer')
    cr._scribe_call = lambda *a, **k: 'I would suggest the name Vector'
    r = client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar'})
    assert r.status_code == 502
    assert 'usable name' in r.get_json()['error']
    assert 'agent_name' not in _read(client, 'reviewer')


def test_naming_runs_on_the_model_the_type_is_pinned_to(client):
    """A name is a voice decision — the engine that will do the talking is the
    one that should pick it."""
    from mc.blueprints import character_routes as cr
    _mk(client, name='reviewer', model='claude-fable-5')
    seen = {}

    def _fake(model, instruction, body):
        seen['model'] = model
        return 'Quill'
    cr._scribe_call = _fake
    assert client.post('/api/characters/project/reviewer/name',
                       json={'project_id': 'tchar'}).status_code == 200
    assert seen['model'] == 'claude-fable-5'


def test_naming_preserves_the_engine_and_the_body(client):
    from mc.blueprints import character_routes as cr
    _mk(client, name='reviewer', model='claude-fable-5', effort='high')
    cr._scribe_call = lambda *a, **k: 'Quill'
    client.post('/api/characters/project/reviewer/name', json={'project_id': 'tchar'})
    rec = _read(client, 'reviewer')
    # No provider was pinned, so none should appear — naming must not invent
    # engine keys, only carry the ones that were there.
    assert rec['engine'] == {'model': 'claude-fable-5', 'effort': 'high'}
    assert 'You write PRDs' in rec['body']


def test_blank_clears_the_chosen_name(client):
    _mk(client, name='reviewer')
    client.post('/api/characters/project/reviewer/name',
                json={'project_id': 'tchar', 'agent_name': 'Vector'})
    r = client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar', 'agent_name': ''})
    assert r.status_code == 200
    assert 'agent_name' not in _read(client, 'reviewer')


def test_put_omitting_agent_name_leaves_it_alone(client):
    _mk(client, name='reviewer')
    client.post('/api/characters/project/reviewer/name',
                json={'project_id': 'tchar', 'agent_name': 'Vector'})
    client.put('/api/characters/project/reviewer',
               json={'project_id': 'tchar', 'description': 'edited'})
    assert _read(client, 'reviewer')['agent_name'] == 'Vector'


def test_naming_an_unknown_character_404s(client):
    assert client.post('/api/characters/project/nope/name',
                       json={'project_id': 'tchar'}).status_code == 404


class TestVoiceGeneration:
    """MC-943: the hire flow generates `## Voice` from the role in progress,
    before the character exists on disk — so this route takes description +
    body directly rather than a scope/name pair like self-naming does."""

    def test_generates_and_returns_a_voice_section(self, client):
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: (
            "## Voice\n\nYou open with the defect, not the context.\n\n"
            "- **Location first.** \"file.py:12 - this drops the write.\"\n"
            "- You never say \"just\" about a fix you have not run.\n")
        r = client.post('/api/characters/voice',
                        json={'description': 'strict code reviewer',
                              'body': 'You are a strict senior code reviewer.'})
        assert r.status_code == 200
        voice = r.get_json()['voice']
        assert voice.startswith('## Voice')
        assert 'Location first' in voice

    def test_missing_heading_is_supplied_rather_than_refused(self, client):
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: '- **Terse.** Says the number first.'
        r = client.post('/api/characters/voice',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 200
        assert r.get_json()['voice'].startswith('## Voice\n\n- **Terse.**')

    def test_a_fenced_wrapper_is_stripped(self, client):
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: '```markdown\n## Voice\n\n- **Terse.** x\n```'
        r = client.post('/api/characters/voice',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 200
        voice = r.get_json()['voice']
        assert voice == '## Voice\n\n- **Terse.** x'

    def test_blank_model_output_is_a_clear_502_not_a_generic_block(self, client):
        """Fail gracefully: an honest error, never a silent generic voice."""
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: '   '
        r = client.post('/api/characters/voice',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 502
        assert 'usable voice' in r.get_json()['error']

    def test_model_call_failure_is_a_clear_502(self, client):
        from mc.blueprints import character_routes as cr

        def _boom(*a, **k):
            raise RuntimeError('scribe claude call failed (timeout)')
        cr._scribe_call = _boom
        r = client.post('/api/characters/voice',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 502
        assert 'could not reach the model' in r.get_json()['error']

    def test_no_description_and_no_body_is_a_400(self, client):
        r = client.post('/api/characters/voice', json={})
        assert r.status_code == 400

    def test_runs_on_an_explicitly_passed_engine_model(self, client):
        from mc.blueprints import character_routes as cr
        seen = {}

        def _fake(model, instruction, body):
            seen['model'] = model
            return '## Voice\n\n- **Terse.** x'
        cr._scribe_call = _fake
        client.post('/api/characters/voice',
                    json={'description': 'a reviewer', 'body': 'x',
                          'engine': {'model': 'claude-fable-5'}})
        assert seen['model'] == 'claude-fable-5'

    def test_never_persists_anything(self, client):
        """Generation is a preview for the save panel — no file should exist
        afterward, unlike /name and /avatar which write immediately."""
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: '## Voice\n\n- **Terse.** x'
        client.post('/api/characters/voice',
                    json={'description': 'a reviewer', 'body': 'x'})
        written = list(client.global_dir.glob('*.md')) if client.global_dir.exists() else []
        assert written == []


class TestMove:
    """A persona's home was decided once, at creation, and could never change:
    Ron wrote a marketing persona into one project with no way to promote it to
    global or hand it to another short of retyping the whole thing."""

    def _mk_project(self, client, **over):
        r = client.post('/api/characters', json=_payload(
            name='social-media-strategist',
            avatar='fig:courier', skills=['frontend-design'], **over))
        assert r.status_code == 201, r.get_json()
        # The self-chosen name is set through its own route, not on create.
        assert client.post(
            '/api/characters/project/social-media-strategist/name',
            json={'agent_name': 'Posy', 'project_id': 'tchar'}).status_code == 200

    def test_project_to_global_carries_the_whole_record(self, client):
        self._mk_project(client)
        r = client.post('/api/characters/project/social-media-strategist/move'
                        '?project_id=tchar', json={'to_scope': 'global'})
        assert r.status_code == 200, r.get_json()
        rec = r.get_json()['character']
        # Everything, not just the body: an avatar or a pinned engine silently
        # dropped by a move is a persona that behaves differently afterwards.
        assert rec['scope'] == 'global' and rec['agent_name'] == 'Posy'
        assert rec['avatar'] == 'fig:courier'
        assert rec['skills'] == ['frontend-design']
        moved = (client.global_dir / 'social-media-strategist.md').read_text(encoding='utf-8')
        assert 'strict senior code reviewer' in moved
        # And it is GONE from the old home — a move, not a copy.
        assert not (client.proj_agents / 'social-media-strategist.md').exists()
        assert (client.global_dir / 'social-media-strategist.md').exists()

    def test_global_to_project(self, client):
        assert client.post('/api/characters', json=_payload(
            name='helper', scope='global', project_id=None)).status_code == 201
        r = client.post('/api/characters/global/helper/move',
                        json={'to_scope': 'project', 'to_project_id': 'tchar'})
        assert r.status_code == 200, r.get_json()
        assert (client.proj_agents / 'helper.md').exists()
        assert not (client.global_dir / 'helper.md').exists()

    def test_a_collision_refuses_and_leaves_BOTH_files_standing(self, client):
        """Copy-then-delete, in that order, so a failure anywhere keeps the
        original. The body is the part nobody can retype from memory."""
        self._mk_project(client)
        assert client.post('/api/characters', json=_payload(
            name='social-media-strategist', scope='global',
            project_id=None)).status_code == 201
        r = client.post('/api/characters/project/social-media-strategist/move'
                        '?project_id=tchar', json={'to_scope': 'global'})
        assert r.status_code == 409
        assert 'already lives there' in r.get_json()['error']
        assert (client.proj_agents / 'social-media-strategist.md').exists()
        assert (client.global_dir / 'social-media-strategist.md').exists()

    def test_moving_somewhere_it_already_is_is_refused(self, client):
        self._mk_project(client)
        r = client.post('/api/characters/project/social-media-strategist/move'
                        '?project_id=tchar',
                        json={'to_scope': 'project', 'to_project_id': 'tchar'})
        assert r.status_code == 400

    def test_an_unknown_character_is_a_404_not_an_empty_file(self, client):
        r = client.post('/api/characters/global/nobody/move',
                        json={'to_scope': 'project', 'to_project_id': 'tchar'})
        assert r.status_code == 404

    def test_a_project_with_no_folder_cannot_be_a_destination(self, client):
        assert client.post('/api/characters', json=_payload(
            name='helper', scope='global', project_id=None)).status_code == 201
        r = client.post('/api/characters/global/helper/move',
                        json={'to_scope': 'project', 'to_project_id': 'nopath'})
        assert r.status_code == 400
        assert (client.global_dir / 'helper.md').exists()


# ── Self-chosen faces (Ron, 2026-08-26) ──────────────────────────────────────
#
# The sibling of self-naming: POST .../avatar with no body asks the model to
# pick a figure off this install's roster. Same engine rule, same refusal
# discipline — a face nobody asked for is worse than no face.

class TestSelfChosenFace:

    @pytest.fixture(autouse=True)
    def _figures(self, monkeypatch):
        from mc import characters as ch
        monkeypatch.setattr(ch, 'list_figures',
                            lambda: ['courier', 'scholar', 'lamplighter'])

    def test_a_named_figure_is_stored_as_a_fig_ref(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        cr._scribe_call = lambda *a, **k: 'courier'
        r = client.post('/api/characters/project/reviewer/avatar',
                        json={'project_id': 'tchar'})
        assert r.status_code == 200
        assert _read(client, 'reviewer')['avatar'] == 'fig:courier'

    def test_a_figure_named_inside_a_sentence_still_resolves(self, client):
        """Asked for one word off a list, a model still answers 'The courier.'
        — one unambiguous hit is a choice, not a guess."""
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        cr._scribe_call = lambda *a, **k: 'The courier.'
        r = client.post('/api/characters/project/reviewer/avatar',
                        json={'project_id': 'tchar'})
        assert r.status_code == 200 and r.get_json()['avatar'] == 'fig:courier'

    def test_two_figures_in_one_answer_are_refused(self, client):
        """It listed options instead of choosing. Taking the first would be a
        coin flip wearing a decision."""
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        cr._scribe_call = lambda *a, **k: 'either the scholar or the courier'
        r = client.post('/api/characters/project/reviewer/avatar',
                        json={'project_id': 'tchar'})
        assert r.status_code == 502
        assert 'avatar' not in _read(client, 'reviewer')

    def test_prose_with_no_figure_is_refused(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        cr._scribe_call = lambda *a, **k: 'I do not think any of these fit'
        assert client.post('/api/characters/project/reviewer/avatar',
                           json={'project_id': 'tchar'}).status_code == 502

    def test_an_emoji_answer_is_kept_as_the_face(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        cr._scribe_call = lambda *a, **k: '\U0001F989'
        r = client.post('/api/characters/project/reviewer/avatar',
                        json={'project_id': 'tchar'})
        assert r.status_code == 200 and r.get_json()['avatar'] == '\U0001F989'

    def test_choosing_a_face_runs_on_the_pinned_model(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer', model='claude-fable-5')
        seen = {}

        def _fake(model, instruction, body):
            seen['model'] = model
            seen['instruction'] = instruction
            return 'courier'
        cr._scribe_call = _fake
        assert client.post('/api/characters/project/reviewer/avatar',
                           json={'project_id': 'tchar'}).status_code == 200
        assert seen['model'] == 'claude-fable-5'
        # The roster has to reach the model, or it invents a figure that this
        # install cannot draw.
        assert 'lamplighter' in seen['instruction']

    def test_choosing_a_face_preserves_the_name_engine_and_body(self, client):
        """This path rewrites the file whole — the same trap /name had."""
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer', model='claude-fable-5', effort='high')
        client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar', 'agent_name': 'Vector'})
        cr._scribe_call = lambda *a, **k: 'courier'
        client.post('/api/characters/project/reviewer/avatar',
                    json={'project_id': 'tchar'})
        rec = _read(client, 'reviewer')
        assert rec['agent_name'] == 'Vector'
        assert rec['engine'] == {'model': 'claude-fable-5', 'effort': 'high'}
        assert 'You write PRDs' in rec['body']

    def test_a_face_can_be_set_by_hand_and_cleared(self, client):
        _mk(client, name='reviewer')
        assert client.post('/api/characters/project/reviewer/avatar',
                           json={'project_id': 'tchar',
                                 'avatar': 'fig:scholar'}).status_code == 200
        assert _read(client, 'reviewer')['avatar'] == 'fig:scholar'
        assert client.post('/api/characters/project/reviewer/avatar',
                           json={'project_id': 'tchar',
                                 'avatar': ''}).status_code == 200
        assert 'avatar' not in _read(client, 'reviewer')

    def test_an_unknown_character_404s(self, client):
        r = client.post('/api/characters/project/nobody/avatar',
                        json={'project_id': 'tchar'})
        assert r.status_code == 404

    def test_faces_already_worn_are_named_in_the_prompt(self, client):
        """Two agents sharing a face makes the Floor unreadable — the picker
        is blind to the others unless the roster is handed to it."""
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer')
        _mk(client, name='scout')
        client.post('/api/characters/project/scout/avatar',
                    json={'project_id': 'tchar', 'avatar': 'fig:scholar'})
        seen = {}

        def _fake(model, instruction, body):
            seen['instruction'] = instruction
            return 'courier'
        cr._scribe_call = _fake
        client.post('/api/characters/project/reviewer/avatar',
                    json={'project_id': 'tchar'})
        assert 'do NOT reuse' in seen['instruction']
        assert 'scholar' in seen['instruction'].split('do NOT reuse')[1]


# ── Identity suggestion (MC-871 defect B) ────────────────────────────────────
# A hire has to land on the roster with a name and a face already picked —
# unlike /name and /avatar (a deliberate, retryable manual action on an
# EXISTING character), this runs on a draft with no scope/name yet, same
# reasoning as /voice, and it must never come back empty: a model failure or a
# collision falls back to a deterministic pick rather than shipping a blank.

class TestSuggestIdentity:

    def test_name_in_another_project_is_excluded(self, client, monkeypatch, tmp_path):
        from mc import characters as ch
        from mc.blueprints import character_routes as cr
        other = tmp_path / 'other-project'
        other.mkdir()
        ch.write_character('project', 'existing', 'Existing agent', 'Role',
                           project_path=str(other), agent_name='Juniper')
        monkeypatch.setattr(cr, 'load_projects', lambda: [
            {'id': 'other', 'project_path': str(other)}])
        monkeypatch.setattr(cr, '_scribe_call', lambda *a: 'juniper')
        r = client.post('/api/characters/identity', json={'description': 'new role'})
        assert r.status_code == 200
        assert r.get_json()['agent_name'].casefold() != 'juniper'
        # The save guard also catches a stale suggestion or a manual collision.
        r = client.post('/api/characters', json=_payload(agent_name='JUNIPER'))
        assert r.status_code == 400
        assert 'already taken' in r.get_json()['error']
        assert not (client.proj_agents / 'code-reviewer.md').exists()

    def test_fallback_pool_exhaustion_does_not_reuse_a_name(self):
        from mc.blueprints import character_routes as cr
        taken = cr._FALLBACK_NAMES + [n + ' 2' for n in cr._FALLBACK_NAMES]
        assert cr._fallback_name(taken).casefold() not in {n.casefold() for n in taken}

    def test_exclusion_does_not_hide_same_slug_in_other_scope(self, client):
        from mc.blueprints import character_routes as cr
        client.post('/api/characters', json=_payload(
            scope='global', agent_name='Juniper'))
        assert 'Juniper' in cr._taken_agent_names(
            str(client.proj_agents.parent.parent), 'code-reviewer', 'project')

    def test_overwrite_can_keep_its_own_name(self, client):
        payload = _payload(agent_name='Juniper')
        assert client.post('/api/characters', json=payload).status_code == 201
        assert client.post('/api/characters', json={**payload, 'overwrite': True}).status_code == 201

    @pytest.fixture(autouse=True)
    def _figures(self, monkeypatch):
        from mc import characters as ch
        monkeypatch.setattr(ch, 'list_figures',
                            lambda: ['courier', 'scholar', 'lamplighter'])

    def test_suggests_a_name_and_a_face(self, client):
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda model, prompt, payload: (
            'Vector' if 'Choose the name' in prompt else 'courier')
        r = client.post('/api/characters/identity',
                        json={'description': 'strict code reviewer',
                              'body': 'You are a strict senior code reviewer.'})
        assert r.status_code == 200
        data = r.get_json()
        assert data['agent_name'] == 'Vector'
        assert data['avatar'] == 'fig:courier'

    def test_no_description_and_no_body_is_a_400(self, client):
        r = client.post('/api/characters/identity', json={})
        assert r.status_code == 400

    def test_model_failure_falls_back_rather_than_502ing(self, client):
        """Unlike /name and /avatar, a hire cannot land with a blank identity —
        there is no later manual retry built into the save panel flow."""
        from mc.blueprints import character_routes as cr

        def _boom(*a, **k):
            raise RuntimeError('scribe claude call failed (timeout)')
        cr._scribe_call = _boom
        r = client.post('/api/characters/identity',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 200
        data = r.get_json()
        assert data['agent_name']
        assert data['avatar'].startswith('fig:')

    def test_a_name_that_collides_with_the_live_roster_is_not_shipped(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='reviewer', model='claude-fable-5')
        client.post('/api/characters/project/reviewer/name',
                    json={'project_id': 'tchar', 'agent_name': 'Vector'})
        cr._scribe_call = lambda model, prompt, payload: (
            'Vector' if 'Choose the name' in prompt else 'courier')
        r = client.post('/api/characters/identity',
                        json={'description': 'a reviewer', 'body': 'x',
                              'scope': 'project', 'project_id': 'tchar'})
        assert r.status_code == 200
        assert r.get_json()['agent_name'] != 'Vector'

    def test_a_face_that_collides_with_the_live_roster_is_not_shipped(self, client):
        from mc.blueprints import character_routes as cr
        _mk(client, name='scout', model='claude-fable-5')
        client.post('/api/characters/project/scout/avatar',
                    json={'project_id': 'tchar', 'avatar': 'fig:courier'})
        cr._scribe_call = lambda model, prompt, payload: (
            'Vector' if 'Choose the name' in prompt else 'courier')
        r = client.post('/api/characters/identity',
                        json={'description': 'a reviewer', 'body': 'x',
                              'scope': 'project', 'project_id': 'tchar'})
        assert r.status_code == 200
        assert r.get_json()['avatar'] != 'fig:courier'

    def test_never_persists_anything(self, client):
        from mc.blueprints import character_routes as cr
        cr._scribe_call = lambda *a, **k: 'courier'
        client.post('/api/characters/identity',
                    json={'description': 'a reviewer', 'body': 'x'})
        assert not client.global_dir.exists() or not list(client.global_dir.glob('*.md'))

    def test_no_figures_on_this_install_still_returns_a_name(self, client, monkeypatch):
        from mc import characters as ch
        from mc.blueprints import character_routes as cr
        monkeypatch.setattr(ch, 'list_figures', lambda: [])
        cr._scribe_call = lambda *a, **k: 'Vector'
        r = client.post('/api/characters/identity',
                        json={'description': 'a reviewer', 'body': 'x'})
        assert r.status_code == 200
        data = r.get_json()
        assert data['agent_name']
        assert data['avatar'] == ''


class TestEmojis:
    """`emojis` on a character (Ron, 2026-10-02): on / off / absent (inherit the
    global `agent_emojis_enabled`). Same three-state contract as avatar/skills."""

    def _file(self, client):
        return (client.proj_agents / 'code-reviewer.md').read_text(encoding='utf-8')

    def test_create_stores_and_get_returns_it(self, client):
        r = client.post('/api/characters', json=_payload(emojis='on'))
        assert r.status_code == 201
        assert r.get_json()['emojis'] == 'on'
        assert 'emojis: on' in self._file(client)

    def test_absent_means_inherit_and_writes_nothing(self, client):
        client.post('/api/characters', json=_payload())
        assert 'emojis' not in client.get(
            '/api/characters/project/code-reviewer?project_id=tchar').get_json()
        assert 'emojis:' not in self._file(client)

    def test_put_sets_clears_and_an_unrelated_put_carries_it(self, client):
        client.post('/api/characters', json=_payload())
        url = '/api/characters/project/code-reviewer'
        assert client.put(url, json={'project_id': 'tchar', 'emojis': 'off'}
                          ).get_json()['emojis'] == 'off'
        # A PUT that does not send the key must not wipe it.
        client.put(url, json={'project_id': 'tchar', 'description': 'Reworded.'})
        assert 'emojis: off' in self._file(client)
        # '' is the editor's "Inherit": clears the key.
        assert 'emojis' not in client.put(
            url, json={'project_id': 'tchar', 'emojis': ''}).get_json()
        assert 'emojis:' not in self._file(client)

    def test_a_bad_value_is_refused_not_read_as_inherit(self, client):
        client.post('/api/characters', json=_payload())
        r = client.put('/api/characters/project/code-reviewer',
                       json={'project_id': 'tchar', 'emojis': 'sometimes'})
        assert r.status_code == 400 and 'emojis must be' in r.get_json()['error']

    def test_move_carries_it(self, client):
        client.post('/api/characters', json=_payload(emojis='on'))
        r = client.post('/api/characters/project/code-reviewer/move'
                        '?project_id=tchar', json={'to_scope': 'global'})
        assert r.status_code == 200, r.get_json()
        assert r.get_json()['character']['emojis'] == 'on'


class TestDeletedBin:
    """DELETE moves the file to a dated bin; restore puts it back (mc/character_bin.py)."""

    def _delete(self, client, scope='project'):
        client.post('/api/characters', json=_payload(scope=scope))
        r = client.delete(f'/api/characters/{scope}/code-reviewer?project_id=tchar')
        assert r.status_code == 200
        return r.get_json()['bin_id']

    @pytest.mark.parametrize('scope', ['project', 'global'])
    def test_restore_brings_back_the_same_bytes(self, client, scope):
        client.post('/api/characters', json=_payload(scope=scope))
        home = client.proj_agents if scope == 'project' else client.global_dir
        before = (home / 'code-reviewer.md').read_bytes()
        entry = self._delete_only(client, scope)
        assert not (home / 'code-reviewer.md').exists()
        listed = client.get('/api/characters/deleted').get_json()
        assert [i['id'] for i in listed['items']] == [entry] and listed['keep_days'] == 30
        assert listed['items'][0]['scope'] == scope and 'body' not in listed['items'][0]
        r = client.post(f'/api/characters/deleted/{entry}/restore')
        assert r.status_code == 200
        assert (home / 'code-reviewer.md').read_bytes() == before
        assert client.get('/api/characters/deleted').get_json()['items'] == []

    def _delete_only(self, client, scope):
        return client.delete(
            f'/api/characters/{scope}/code-reviewer?project_id=tchar').get_json()['bin_id']

    def test_the_bin_is_outside_the_folder_the_engine_loads(self, client):
        self._delete(client, 'global')
        assert list(client.global_dir.rglob('*.md')) == []
        assert client.get('/api/characters').get_json() == []

    def test_a_nested_file_returns_to_its_own_folder(self, client):
        nested = client.global_dir / 'community' / 'aud.md'
        nested.parent.mkdir(parents=True)
        nested.write_text('---\nname: aud\ndescription: d\n---\nbody\n', encoding='utf-8')
        entry = client.delete('/api/characters/global/aud').get_json()['bin_id']
        assert client.post(f'/api/characters/deleted/{entry}/restore').status_code == 200
        assert nested.is_file()

    def test_a_taken_name_is_refused_and_the_entry_stays(self, client):
        entry = self._delete(client)
        client.post('/api/characters', json=_payload(description='the new one'))
        r = client.post(f'/api/characters/deleted/{entry}/restore')
        assert r.status_code == 409
        assert len(client.get('/api/characters/deleted').get_json()['items']) == 1
        r = client.get('/api/characters/project/code-reviewer?project_id=tchar')
        assert r.get_json()['description'] == 'the new one'

    def test_entries_older_than_thirty_days_are_emptied(self, client, monkeypatch):
        from datetime import timedelta
        from mc import character_bin as cb
        entry = self._delete(client)
        now = cb._now()
        monkeypatch.setattr(cb, '_now', lambda: now + timedelta(days=29))
        assert len(client.get('/api/characters/deleted').get_json()['items']) == 1
        monkeypatch.setattr(cb, '_now', lambda: now + timedelta(days=31))
        assert client.get('/api/characters/deleted').get_json()['items'] == []
        assert not (cb.bin_dir() / entry).exists()

    @pytest.mark.parametrize('bad', ['nope', '..', '20261223T000000Z-gone-abcdef'])
    def test_an_unknown_entry_is_a_404(self, client, bad):
        assert client.post(f'/api/characters/deleted/{bad}/restore').status_code == 404

    def test_an_agent_cannot_restore(self, client):
        entry = self._delete(client)
        r = client.post(f'/api/characters/deleted/{entry}/restore', environ_overrides={'HTTP_ORIGIN': ''})
        assert r.status_code == 403
