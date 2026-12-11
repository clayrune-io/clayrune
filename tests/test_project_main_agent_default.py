"""A new project's main agent: Claydo unless the creator picks otherwise.

Covers mc/project_main_agent_default.py, its call site in the create route, the
form's mirror of the default reference, and the behaviour the field exists for:
the first chat with the main agent is the project's one continuing thread while
a scheduled run keeps its own chat.
"""
import json
from pathlib import Path

import pytest
from flask import jsonify, request

from mc import characters, off_record
from mc import project_main_agent_default as mad
from mc.project_ledger_context import is_lead_character

# The route fixtures (isolated DATA_DIR, human routing proof) are the ones the
# project-CRUD tests use.
from tests.test_project_routes import HUMAN, client  # noqa: F401

REPO = Path(__file__).resolve().parent.parent
BUILTIN_ROOT = REPO / 'data' / 'agents' / 'builtin'


@pytest.fixture()
def agents_dir(tmp_path, monkeypatch):
    """An empty global roster; nothing under the real ~/.claude/agents."""
    d = tmp_path / 'global-agents'
    d.mkdir()
    monkeypatch.setattr(characters, 'GLOBAL_AGENTS_DIR', d)
    return d


@pytest.fixture()
def claydo(agents_dir):
    """Claydo installed the way server boot installs it."""
    characters.install_builtin_characters(BUILTIN_ROOT)
    return agents_dir


def _created(client, project_id, body):
    r = client.post(f'/api/project/{project_id}', json=body, headers=HUMAN)
    assert r.status_code == 200, r.get_json()
    return json.loads((client.data_dir / f'{project_id}.json').read_text(encoding='utf-8'))


# ── Claydo's reference ────────────────────────────────────────────────────────

def test_default_reference_is_the_builtin_claydo_on_a_fresh_install(agents_dir):
    assert not mad.default_exists()                 # fresh box, nothing installed yet
    result = characters.install_builtin_characters(BUILTIN_ROOT)
    assert 'claydo' in result['installed']
    assert mad.DEFAULT_MAIN_AGENT == 'global:claydo'
    assert mad.default_exists()
    rec = characters.read_character('global', 'claydo', include_body=False)
    assert (rec['scope'], rec['name']) == ('global', 'claydo')
    # The lead-conversation matcher accepts it as the project's lead.
    assert is_lead_character({'default_character': mad.DEFAULT_MAIN_AGENT}, rec)


def test_form_default_matches_the_server_default():
    js = (REPO / 'static' / 'js' / 'project-form-main-agent.js').read_text(encoding='utf-8')
    assert f"DEFAULT_MAIN_AGENT = '{mad.DEFAULT_MAIN_AGENT}'" in js


# ── seed() ────────────────────────────────────────────────────────────────────

def test_seed_sets_claydo_when_the_body_has_no_choice(claydo):
    rec = {'id': 'p'}
    assert mad.seed(rec, {'name': 'P'}) == 'global:claydo'
    assert rec['default_character'] == 'global:claydo'


@pytest.mark.parametrize('chosen', ['', 'global:other', 'project:mine'])
def test_seed_leaves_an_explicit_choice_alone(claydo, chosen):
    rec = {'id': 'p'}
    assert mad.seed(rec, {'default_character': chosen}) is None
    assert 'default_character' not in rec


def test_seed_never_writes_a_dangling_reference(agents_dir):
    rec = {'id': 'p'}
    assert mad.seed(rec, {'name': 'P'}) is None
    assert 'default_character' not in rec


def test_seed_swallows_a_lookup_failure(claydo, monkeypatch):
    def boom(*a, **kw):
        raise OSError('disk gone')
    monkeypatch.setattr(characters, 'read_character', boom)
    rec = {'id': 'p'}
    assert mad.seed(rec, {}) is None
    assert 'default_character' not in rec


# ── POST /api/project/<id> ────────────────────────────────────────────────────

def test_create_without_a_choice_gets_claydo(client, claydo):
    assert _created(client, 'fresh', {'name': 'Fresh'})['default_character'] == 'global:claydo'


def test_create_without_a_choice_and_no_claydo_leaves_it_unset(client, agents_dir):
    assert 'default_character' not in _created(client, 'bare', {'name': 'Bare'})


def test_create_with_a_picked_agent_keeps_it(client, claydo):
    rec = _created(client, 'picked', {'name': 'Picked', 'default_character': ' Global:builder '})
    assert rec['default_character'] == 'global:builder'     # same normalisation as the settings edit


def test_create_with_none_chosen_stays_without_a_main_agent(client, claydo):
    assert 'default_character' not in _created(client, 'nomain', {'name': 'No', 'default_character': ''})


def test_create_rejects_a_malformed_choice_like_the_settings_edit(client, claydo):
    r = client.post('/api/project/badref', json={'name': 'Bad', 'default_character': 'claydo'}, headers=HUMAN)
    assert r.status_code == 400
    assert not (client.data_dir / 'badref.json').exists()


def test_editing_an_existing_project_never_adds_a_main_agent(client, agents_dir):
    before = _created(client, 'old', {'name': 'Old'})           # created while Claydo was absent
    assert 'default_character' not in before
    characters.install_builtin_characters(BUILTIN_ROOT)         # ...then Claydo arrives
    r = client.post('/api/project/old', json={'name': 'Old, renamed'}, headers=HUMAN)
    assert r.status_code == 200
    after = json.loads((client.data_dir / 'old.json').read_text(encoding='utf-8'))
    assert after['name'] == 'Old, renamed' and 'default_character' not in after


# ── the point of it: one continuing thread, schedule beside it ────────────────

def test_first_chat_with_the_main_agent_becomes_the_lead_and_a_schedule_stays_apart(
        client, claydo, tmp_path, monkeypatch):
    import server
    from mc import lead_conversation
    from mc.blueprints import agent_routes as routes

    project = _created(client, 'leadp', {'name': 'Lead'})
    assert project['default_character'] == 'global:claydo'
    claydo_ref = {'scope': 'global', 'name': 'claydo'}

    live, history, launches, sent = {}, [], [], []

    def spawn(pid, task, resume_id, **kwargs):
        sid = kwargs.get('reuse_session_id') or f'extra-{len(launches)}'
        row = {'session_id': sid, 'project_id': pid, 'status': 'running', 'trigger_type': 'manual',
               'provider_session_id': f'native-{sid}', 'character': claydo_ref}
        launches.append(row)
        history.append(row)
        live[sid] = row
        return sid

    def send(pid):
        body = request.get_json()
        sent.append(body['session_id'])
        return jsonify(ok=True, session_id=body['session_id'])

    def new_chat(task):
        with server.app.test_client() as c:
            r = c.post('/api/project/leadp/agent/dispatch', json=dict(task=task, source='ui'))
            assert r.status_code == 200, r.get_json()
            return r.get_json()

    monkeypatch.setattr(routes, 'load_project', lambda _: project)
    monkeypatch.setattr(routes, 'DATA_DIR', tmp_path / 'projects')
    monkeypatch.setattr(routes, '_load_agent_log', lambda *a, **kw: history)
    monkeypatch.setattr(routes, 'agent_sessions', live)
    monkeypatch.setattr(routes, '_dispatch_agent_internal', spawn)
    monkeypatch.setattr(routes, 'agent_send', send)
    monkeypatch.setattr(off_record, 'snapshot', lambda: {})

    first = new_chat('Hello')                       # no character named: the project default applies
    assert len(launches) == 1 and not sent
    lead_sid = first['session_id']

    # A scheduled run opens its own chat beside the lead.
    scheduled = {'session_id': 'sched-1', 'project_id': 'leadp', 'status': 'running',
                 'trigger_type': 'schedule', 'trigger_id': 'nightly',
                 'provider_session_id': 'native-sched-1', 'character': claydo_ref}
    history.append(scheduled)
    live['sched-1'] = scheduled
    _, selected = lead_conversation.select(
        lead_conversation.link_path(tmp_path / 'projects', 'leadp'), project, list(live.values()) + history)
    assert selected['session_id'] == lead_sid       # the schedule is never the lead

    second = new_chat('Continue')                   # "New chat" lands back in the one thread
    assert second['session_id'] == lead_sid and second['reopened_lead']
    assert sent == [lead_sid] and len(launches) == 1
