"""MC-1248 prompt enrollment, provenance and size limits."""
import pytest

from mc import agent_mail_factory, memory, off_record, project_ledger as ledger
from mc.blueprints import agent_routes as routes
from mc.project_ledger_context import PROMPT_MAX_BYTES, render_projection


@pytest.fixture
def project(tmp_path, monkeypatch):
    import server  # noqa: F401 (wire the normal prompt builder)

    path = tmp_path / 'projects'
    path.mkdir()
    monkeypatch.setattr(routes, 'DATA_DIR', path)
    monkeypatch.setattr(routes, '_APP_DIR', tmp_path)
    monkeypatch.setattr(routes, 'SHARED_RULES_PATH', tmp_path / 'SHARED_RULES.md')
    monkeypatch.setattr(routes, 'agent_sessions', {})
    monkeypatch.setattr(routes.state, 'CONFIG', {'continuity_enabled': True})
    monkeypatch.setattr(memory, '_get_memory_path', lambda project: tmp_path / 'MEMORY.md')
    monkeypatch.setattr(off_record, 'snapshot', lambda: {'forgotten-native': '2026-12-09'})
    monkeypatch.setattr(agent_mail_factory, 'default_root', lambda: tmp_path)
    return {'id': 'library', 'default_character': 'project:guide'}


def _mail(key, sid):
    return ledger.fact('mail_intent_sent', key, '2026-12-09T18:00:00+00:00', sid)


def _block(prompt):
    return next((part for part in prompt.split('\n\n') if part.startswith('--- PROJECT LEDGER')), '')


def test_prompt_and_fresh_rebuild_follow_resolved_project_default(project, monkeypatch):
    ledger.Ledger(routes.DATA_DIR, project['id']).write([_mail('request-1', 'sender')])
    char = {'scope': 'project', 'name': 'guide', 'agent_name': 'Librarian'}
    session = {'session_id': 'reader', 'character': char, 'trigger_type': 'manual'}
    routes.agent_sessions['reader'] = session
    monkeypatch.setattr(routes, '_session_character_parts', lambda *_: ('', 'Librarian', []))
    expected = 'Waiting on the user (1)'
    prompt = routes._build_agent_context(project, character_meta=char, session_id='reader')
    assert expected in _block(prompt)
    assert expected in _block(routes._fresh_context_for(project, session))

    # Equal display name, different identity. The old prompt is byte-identical.
    other = dict(char, scope='global')
    no_selection = dict(project, default_character=None)
    assert routes._build_agent_context(project, character_meta=other, session_id='reader') == (
        routes._build_agent_context(no_selection, character_meta=other, session_id='reader'))
    for shape in ({'source': 'agent'}, {'trigger_type': 'schedule'}, {'incognito': True},
                  {'consumer_unattended': True}):
        assert not _block(routes._build_agent_context(project, character_meta=char,
                                                      session_id='reader', **shape))
    assert not _block(routes._build_agent_context(no_selection, character_meta=char, session_id='reader'))
    assert not _block(routes._build_agent_context(project, character_name='Librarian', session_id='reader'))


def test_projection_filters_private_sources_and_resumed_readers(project, monkeypatch):
    rows = [{'session_id': 'marked', 'incognito': True, 'task': 'Private task text'},
            {'session_id': 'forgotten', 'provider_session_id': 'forgotten-native', 'task': 'Forgotten task text'},
            {'session_id': 'another', 'character': {'display_name': 'Librarian'},
             'task': '[Now 2026-12-09 10:15 PST]\n\nOrder a book\nprivate continuation'}]
    monkeypatch.setattr(routes, '_load_agent_log', lambda pid, **kwargs: rows)
    store = ledger.Ledger(routes.DATA_DIR, project['id'])
    store.write([_mail('visible', 'another'), _mail('private-intent', 'marked'),
                 _mail('forgotten-intent', 'forgotten'),
                 ledger.fact('child_turn_ended', 'private-parent', 2, 'child', parent_session_id='marked')])
    char = {'scope': 'project', 'name': 'guide'}
    prompt = _block(routes._build_agent_context(project, character_meta=char, session_id='reader'))
    assert '"Librarian" · "Mail from the chat about Order a book"' in prompt and 'visible' in prompt
    assert not any(value in prompt for value in ('private-intent', 'forgotten-intent', 'private-parent',
                                                  'Private task text', 'Forgotten task text', 'private continuation'))
    for sid, native in [('marked', ''), ('new-id', 'forgotten-native'), ('forgotten', '')]:
        assert not _block(routes._build_agent_context(project, character_meta=char, session_id=sid,
                                                      resumed_from=native))
    monkeypatch.setattr(off_record, 'snapshot', lambda: None)
    assert not _block(routes._build_agent_context(project, character_meta=char, session_id='reader'))


def _entry(status, key, sid, text='', *, opened=True, event=None):
    value = ledger.fact(event or status, key, 5, sid)
    return {**value, 'details': {'reported_text': text}, 'status': status, 'open': opened}


def test_whole_attributed_lines_fit_byte_budget_and_keep_each_category():
    entries = [
        _entry('continuity_promise', 'own', 'lead', 'own promise'),
        _entry('continuity_thread', 'unattributed', None, 'legacy prose'),
        _entry('continuity_thread', 'automated', 'schedule', 'AUTOMATED TEXT'),
        _entry('continuity_thread', 'manual', 'other-chat', 'quoted "report"\n' + '猫' * 130),
        _entry('landed', 'closed', 'child', opened=False),
        _entry('waiting_on_owner', 'request', 'other-chat', event='mail_intent_sent'),
        _entry('finished_not_landed', 'report', 'child', event='child_turn_ended'),
        _entry('shipped_awaiting_restart', 'release', None, event='master_commit'),
    ]
    entries.extend(_entry('continuity_promise', str(i), 'other-chat', '猫' * 200) for i in range(100))
    block = render_projection({'entries': entries}, 'lead', manual_ids={'other-chat'}, server_project=True)
    assert len(block.encode('utf-8')) <= PROMPT_MAX_BYTES
    assert 'Other chat made a commitment (100)' in block and block.endswith('+97 more')
    assert 'Shipped, awaiting server restart' in block
    assert 'Waiting on the user' in block and 'Finished, landing unconfirmed' in block
    assert r'"quoted \"report\""' in block and 'other-chat]' in block
    assert 'schedule]' in block
    assert not any(value in block for value in ('own promise', 'legacy prose', 'AUTOMATED TEXT', 'closed]'))
    nonserver = render_projection({'entries': entries}, 'lead', manual_ids=set(), server_project=False)
    assert 'awaiting server restart' not in nonserver
