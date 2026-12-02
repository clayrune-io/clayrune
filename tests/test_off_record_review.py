"""Regression tests for the pre-merge review of off-the-record chats
(2026-12-01, nine findings). Each test asserts the SAFE behaviour and failed
on e85e55f6. The forget-side half is in test_conversation_forget_review.py.

  1  subagent transcripts of an off-the-record chat reach the search index
  2  a Forget that lands during the Scribe call is overwritten
  3  a missing registry puts forgotten chats back on the record
  4  Desk voice seeding reads marked transcripts
  6  the agent-log route hands off-the-record text to any caller
  7  a live off-the-record task is put in other agents' prompts
  8  Undo after a resume leaves the conversation off the record
  9  a new transcript id is not marked while the registry is unreadable
"""
import json

import pytest

from mc import (agent_runtime, conversation_forget, incognito_registry, off_record,
                off_record_repair)
from tests.test_off_record import (  # noqa: F401  (env is a fixture)
    DASHBOARD, env, _incognito_session, _normal_row, _seed, _transcript)


@pytest.fixture
def unattributed(monkeypatch):
    """pytest itself may run under a managed agent: pin OS attribution to
    "not an agent" so the headers alone decide who is reading."""
    from mc import caller_attribution as ca
    monkeypatch.setattr(ca, 'attribute_caller',
                        lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED))


def _sub_transcript(tdir, parent, name, text, *, under=()):
    d = tdir / parent / 'subagents'
    for part in under:
        d = d / part
    d.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text},
                         'timestamp': '2026-12-01T00:00:00Z'}),
             json.dumps({'type': 'assistant',
                         'message': {'content': [{'type': 'text', 'text': 'answer about ' + text}]},
                         'timestamp': '2026-12-01T00:00:01Z'})]
    path = d / f'{name}.jsonl'
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path


def _forget(env, conversation_id='csid-normal-1'):
    return conversation_forget.forget(
        env.project, conversation_id, rows=env.srv._load_agent_log('offrec'),
        live_sessions=[], update_agent_log=env.srv._bp_agent._update_agent_log)


# ── finding 1: subagent transcripts ─────────────────────────────────────────

def test_subagent_transcript_of_an_incognito_chat_is_not_indexed(env):
    import mc.memory_fts as fts
    _transcript(env.tdir, 'csid-private-1', [
        ('user', 'the zebrafinch budget question'),
        ('assistant', 'the zebrafinch budget is forty units')])
    _sub_transcript(env.tdir, 'csid-private-1', 'agent-a1b2c3',
                    'research the quokka ledger for the zebrafinch budget')
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'zebrafinch') == []
    assert fts.cold_search(env.project, 'quokka') == []


def test_a_subagent_transcript_is_owned_by_the_conversation_above_it(env):
    task_tool = env.tdir / 'csid-private-1' / 'subagents' / 'agent-a1.jsonl'
    workflow = env.tdir / 'csid-private-1' / 'subagents' / 'workflows' / 'wf_1' / 'agent-b2.jsonl'
    top = env.tdir / 'csid-private-1.jsonl'
    assert off_record.transcript_owner_ids(task_tool) == ['agent-a1', 'csid-private-1']
    assert 'csid-private-1' in off_record.transcript_owner_ids(workflow)
    assert off_record.transcript_owner_ids(top) == ['csid-private-1']
    assert not off_record.path_off_record(task_tool)
    off_record.mark(['csid-private-1'])
    assert off_record.path_off_record(task_tool) and off_record.path_off_record(workflow)
    assert not off_record.path_off_record(env.tdir / 'csid-normal-1' / 'subagents' / 'agent-a1.jsonl')
    env.registry.write_text('{ not json', encoding='utf-8')
    assert off_record.path_off_record(env.tdir / 'csid-normal-1.jsonl')     # fails closed


def test_forget_purges_subagent_rows_and_undo_makes_them_searchable_again(env):
    import mc.memory_fts as fts
    _transcript(env.tdir, 'csid-normal-1', [
        ('user', 'document the kestrel pipeline'),
        ('assistant', 'kestrel pipeline documented in full')])
    _sub_transcript(env.tdir, 'csid-normal-1', 'agent-d4e5f6',
                    'summarise the wombat invoices for the kestrel pipeline')
    _seed(env, _normal_row())
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'wombat') != []      # precondition

    result = _forget(env)
    assert fts.cold_search(env.project, 'wombat') == []      # purged by the forget itself
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'kestrel') == []
    assert fts.cold_search(env.project, 'wombat') == []      # and not re-indexed

    conversation_forget.undo(env.project, result['forget_id'], data_dir=env.srv.DATA_DIR,
                             rows=env.srv._load_agent_log('offrec'),
                             update_agent_log=env.srv._bp_agent._update_agent_log)
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'wombat') != []


# ── finding 2: a Forget during the Scribe call ──────────────────────────────

def _memory_text(env):
    import mc.memory as m
    text = ''
    for path in (m._get_session_log_path(env.project), m._get_memory_path(env.project)):
        if path.exists():
            text += path.read_text(encoding='utf-8')
    return text


def test_forget_during_scribe_leaves_no_entry(env, monkeypatch):
    import mc.memory as m
    session = {'project_id': 'offrec', 'session_id': 'mcsess000009', 'incognito': False,
               'claude_session_id': 'csid-race-1', 'task': 'the ibis merger task',
               'trigger_type': 'manual', 'log_lines': ['the ibis answer']}

    def slow_scribe(project, sess):
        off_record.mark(['csid-race-1', 'mcsess000009'])   # the Forget, mid-call
        return 'the ibis merger closes friday', 'extracted'
    stats = []
    monkeypatch.setattr(m, '_scribe_extract', slow_scribe)
    monkeypatch.setattr(m, '_scribe_stat', lambda pid, what, *a, **k: stats.append(what))
    assert m._write_session_memory(env.project, session, 'completed', 'the ibis answer',
                                   '2026-12-01') is False
    assert 'ibis' not in _memory_text(env)
    # It was the second gate, under the write lock, that stopped it: the
    # Scribe call ran and the write was reached.
    assert 'scribe_refused:off_record' in stats


def test_commit_refuses_under_the_lock_and_writes_nothing(env):
    """The checkpointer's two commits pass the same `refuse_if`."""
    import mc.memory as m
    session = {'session_id': 'mcsess000011', 'claude_session_id': 'csid-ckpt-1'}
    recheck = off_record.Recheck(session)
    entry = '- [2026-12-01] **the heron checkpoint** _(live)_ — heron progress'
    rec = {'session_id': 'mcsess000011', 'running_summary': 'heron progress'}
    off_record.mark(['csid-ckpt-1'])
    assert m._commit_managed_entry(env.project, mem_entry=entry, wm_upsert=rec,
                                   supersede_sid='mcsess000011', refuse_if=recheck) is False
    assert recheck.refused is True
    assert 'heron' not in _memory_text(env)

    off_record.unmark(['csid-ckpt-1'])
    recheck = off_record.Recheck(session)
    m._commit_managed_entry(env.project, mem_entry=entry, wm_upsert=rec,
                            supersede_sid='mcsess000011', refuse_if=recheck)
    assert recheck.refused is False
    assert 'heron progress' in _memory_text(env)


# ── finding 3: a missing registry ───────────────────────────────────────────

def _lose_registry(env):
    """The registry is gone and a NEW process starts: nothing remembers the
    marks. (A file removed under a running server is answered from what the
    process last read, see test_off_record_rereview.py.)"""
    env.registry.unlink()
    incognito_registry._pending.clear()
    incognito_registry._last_good.clear()


def test_missing_registry_keeps_a_forgotten_chat_off_record(env):
    """The forgotten row says so itself, so the gate holds with no registry."""
    _seed(env, _normal_row())
    _forget(env)
    row = env.srv._load_agent_log('offrec')[0]
    assert row['off_record'] is True
    _lose_registry(env)
    assert off_record.snapshot() == {}               # a fresh install looks the same
    assert off_record.is_off_record(row)
    assert off_record.on_record([row]) == []
    assert off_record.agent_view([row])[0]['task'] == ''


def test_missing_registry_keeps_the_forgotten_row_out_of_the_search_index(env):
    import mc.memory_fts as fts
    _seed(env, _normal_row())
    _forget(env)
    _lose_registry(env)
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'kestrel') == []


def test_startup_repair_rebuilds_the_registry_from_rows_and_forget_records(env):
    _transcript(env.tdir, 'csid-normal-1', [('user', 'document the kestrel pipeline'),
                                            ('assistant', 'kestrel pipeline documented')])
    _seed(env, _normal_row())
    _forget(env)
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _lose_registry(env)
    assert not agent_runtime.is_transcript_incognito('csid-normal-1')   # the hole

    done = off_record_repair.rebuild_marks()

    marks = off_record.snapshot()
    assert {'csid-normal-1', 'mcsess000002', 'csid-private-1', 'mcsess000001'} <= set(marks)
    assert done['marked'] >= 4
    assert agent_runtime.is_transcript_incognito('csid-normal-1')
    assert off_record_repair.rebuild_marks()['marked'] == 0             # idempotent


def test_startup_repair_uses_the_forget_record_when_the_rows_lost_their_marker(env):
    """A restored agent log from before the forget has unmarked rows; the
    forget record (the tombstone) still names the conversation."""
    _seed(env, _normal_row())
    _forget(env)
    off_record.set_row_marker(env.srv._bp_agent._update_agent_log, 'offrec',
                              ['csid-normal-1'], False)
    _lose_registry(env)
    off_record_repair.rebuild_marks()
    assert off_record.is_off_record(env.srv._load_agent_log('offrec')[0])


def test_a_fresh_install_with_no_registry_is_on_the_record(env):
    """`missing = everything off the record` would be wrong too."""
    _seed(env, _normal_row())
    assert not env.registry.exists()
    row = env.srv._load_agent_log('offrec')[0]
    assert not off_record.is_off_record(row)
    assert off_record_repair.rebuild_marks()['marked'] == 0
    assert off_record.snapshot() == {}


def test_a_resumed_forgotten_chat_stamps_its_new_row(env):
    _seed(env, _normal_row())
    _forget(env)
    resumed = {'project_id': 'offrec', 'session_id': 'mcsess-resumed', 'incognito': False,
               'status': 'completed', 'task': 'more kestrel work',
               'claude_session_id': 'csid-normal-1', 'provider': 'claude',
               'trigger_type': 'manual', 'log_lines': ['more kestrel work done']}
    env.srv._bp_agent._log_agent_completion_body(resumed)
    row = next(r for r in env.srv._load_agent_log('offrec') if r['session_id'] == 'mcsess-resumed')
    assert row['off_record'] is True
    assert 'mcsess-resumed' in off_record.snapshot()
    _lose_registry(env)
    assert off_record.is_off_record(row)


def test_resuming_after_the_registry_was_lost_marks_the_conversation_again(env):
    _seed(env, _normal_row())
    _forget(env)
    _lose_registry(env)
    rows = env.srv._load_agent_log('offrec')
    assert off_record.heal_from_rows('csid-normal-1', rows) is True
    assert {'csid-normal-1', 'mcsess000002'} <= set(off_record.snapshot())
    assert off_record.heal_from_rows('csid-unknown', rows) is False


def test_registry_merge_is_a_union_and_never_shrinks(env):
    off_record.mark(['kept-live-1'])
    stamp = off_record.snapshot()['kept-live-1']
    added = incognito_registry.merge(env.registry, {'from-backup-1': '2026-11-01T00:00:00Z',
                                                    'kept-live-1': '2020-01-01T00:00:00Z'})
    assert added == ['from-backup-1']
    marks = off_record.snapshot()
    assert marks == {'kept-live-1': stamp, 'from-backup-1': '2026-11-01T00:00:00Z'}
    env.registry.write_text('{ not json', encoding='utf-8')
    with pytest.raises(OSError):
        incognito_registry.merge(env.registry, {'x-1': ''})
    with pytest.raises(ValueError):
        off_record_repair.merge_archived_registry(b'["not", "a", "mapping"]', env.registry)


# ── finding 4: Desk voice seeding ───────────────────────────────────────────

def _typed(env, csid, text):
    rec = {'type': 'user', 'cwd': env.project['project_path'],
           'message': {'role': 'user', 'content': text},
           'timestamp': '2026-12-01T00:00:00Z'}
    (env.tdir / f'{csid}.jsonl').write_text(json.dumps(rec) + '\n', encoding='utf-8')


def test_desk_voice_seed_skips_marked_transcripts(env):
    from mc import desk_voice_seed
    private = 'please keep the pangolin salary numbers between us for now'
    forgotten = 'the okapi reorganisation plan should stay out of everything'
    plain = 'an ordinary message about the heron release notes for tomorrow'
    _typed(env, 'csid-private-1', private)
    _typed(env, 'csid-normal-1', forgotten)
    _typed(env, 'csid-plain-1', plain)
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row())
    _forget(env)

    samples = desk_voice_seed.collect(env.srv.DATA_DIR, transcript_root=env.tdir.parent)
    assert private not in samples and forgotten not in samples
    assert plain in samples                          # control: the reader does read


# ── finding 6: the listing routes ───────────────────────────────────────────

def test_agent_log_route_serves_off_record_text_to_the_dashboard_only(env, unattributed):
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row(), _normal_row(session_id='mcsess000005', claude_session_id='csid-plain-1',
                                          claude_session_ids=['csid-plain-1'],
                                          task='the heron release notes', summary='heron notes sent'))
    _forget(env)
    client = env.srv.app.test_client()

    agent = client.get('/api/project/offrec/agent/log')
    body = agent.get_data(as_text=True)
    assert 'forty units' not in body and 'zebrafinch' not in body     # the incognito chat
    assert 'kestrel' not in body                                      # the forgotten chat
    assert 'heron notes sent' in body                                 # an ordinary chat is whole
    rows = {r['session_id']: r for r in agent.get_json()}
    private = rows['mcsess000001']
    assert private['redacted'] is True and private['off_record'] is True
    assert private['task'] == '' and private['summary'] == ''
    assert private['claude_session_id'] == 'csid-private-1' and private['status'] == 'completed'
    assert 'first_user' not in private and 'last_user' not in private
    assert rows['mcsess000002']['redacted'] is True

    person = client.get('/api/project/offrec/agent/log', headers=DASHBOARD).get_data(as_text=True)
    assert 'forty units' in person and 'kestrel' in person


def test_conversation_list_hides_off_record_chats_from_an_agent_caller(env, unattributed):
    _transcript(env.tdir, 'csid-private-1', [('user', 'the zebrafinch budget question'),
                                             ('assistant', 'forty units')])
    _transcript(env.tdir, 'csid-plain-1', [('user', 'the heron release notes'),
                                           ('assistant', 'sent')])
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row(session_id='mcsess000005', claude_session_id='csid-plain-1',
                           claude_session_ids=['csid-plain-1'], task='the heron release notes'))
    client = env.srv.app.test_client()
    url = '/api/project/offrec/conversations?limit=20'

    agent = client.get(url)
    assert 'zebrafinch' not in agent.get_data(as_text=True)
    assert [c['claude_session_id'] for c in agent.get_json()] == ['csid-plain-1']
    person = {c['claude_session_id'] for c in client.get(url, headers=DASHBOARD).get_json()}
    assert person == {'csid-private-1', 'csid-plain-1'}


@pytest.mark.parametrize('headers, human', [
    ({}, False),                                                     # an agent's curl
    ({'Origin': 'http://localhost:5199'}, True),
    ({'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}, True),
    ({'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'navigate'}, False),   # a pane driven to the URL
    ({'Sec-Fetch-Site': 'none', 'Sec-Fetch-Mode': 'navigate'}, False),          # a typed URL
    ({'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'cors'}, False),
])
def test_is_human_reader_reads_the_browser_headers(env, unattributed, headers, human):
    from mc import human_only_gate
    with env.srv.app.test_request_context('/api/project/offrec/agent/log', headers=headers):
        assert human_only_gate.is_human_reader() is human


def test_is_human_reader_refuses_a_managed_agent_whatever_it_sends(env, monkeypatch):
    from mc import caller_attribution as ca
    from mc import human_only_gate
    monkeypatch.setattr(ca, 'attribute_caller',
                        lambda *a, **k: ca.Attribution(ca.ATTRIBUTED, session_id='mcsess000001'))
    headers = {'Origin': 'http://localhost:5199', **DASHBOARD}
    with env.srv.app.test_request_context('/api/project/offrec/agent/log', headers=headers):
        assert human_only_gate.is_human_reader() is False


# ── finding 7: the coordination roster ──────────────────────────────────────

def _live(env, session):
    from mc import state
    state.agent_sessions[session['session_id']] = session
    mgr = env.srv._bp_agent.get_manager('offrec')
    with mgr.lock:
        if hasattr(mgr.session_ids, 'add'):
            mgr.session_ids.add(session['session_id'])
        else:
            mgr.session_ids.append(session['session_id'])


def test_off_record_sessions_are_not_on_the_coordination_roster(env, monkeypatch):
    from mc import state
    from mc.blueprints import coordination_routes as coord
    monkeypatch.setattr(coord, 'enabled', lambda: True)
    private = _incognito_session(status='running', task='negotiate the axolotl severance terms')
    forgotten = {'project_id': 'offrec', 'session_id': 'mcsess-forgot', 'incognito': False,
                 'status': 'running', 'task': 'revise the narwhal layoffs memo',
                 'claude_session_id': 'csid-forgot-1'}
    plain = {'project_id': 'offrec', 'session_id': 'mcsess-plain', 'incognito': False,
             'status': 'running', 'task': 'review the heron severance checklist',
             'claude_session_id': 'csid-plain-1'}
    off_record.mark(['csid-forgot-1'])
    for s in (private, forgotten, plain):
        _live(env, s)
    try:
        live = [x for _, x in coord._live_sessions('offrec')]
        assert plain in live                          # control: the roster does list
        assert private not in live and forgotten not in live
        block = json.dumps(coord.sibling_activity(
            'offrec', 'someone-else', 'review the axolotl narwhal heron severance terms'), default=str)
        assert 'heron severance checklist' in block
        assert 'axolotl' not in block and 'narwhal' not in block

        env.registry.write_text('{ not json', encoding='utf-8')   # unreadable: nobody is listed
        assert coord._live_sessions('offrec') == []
    finally:
        for s in (private, forgotten, plain):
            state.agent_sessions.pop(s['session_id'], None)


# ── finding 8: Undo after a resume ──────────────────────────────────────────

def test_undo_after_a_resume_puts_the_whole_conversation_back(env):
    _seed(env, _normal_row())
    result = _forget(env)
    resumed = {'project_id': 'offrec', 'session_id': 'mcsess-resumed',
               'claude_session_id': 'csid-normal-1', 'incognito': False}
    off_record.note_session_ids(resumed)          # what _note_claude_sid does on resume
    assert off_record.is_off_record(resumed) and 'mcsess-resumed' in off_record.snapshot()

    out = conversation_forget.undo(env.project, result['forget_id'], data_dir=env.srv.DATA_DIR,
                                   rows=env.srv._load_agent_log('offrec'), live_sessions=[resumed],
                                   update_agent_log=env.srv._bp_agent._update_agent_log)

    assert not off_record.is_off_record(resumed)
    assert 'mcsess-resumed' in out['ids_unmarked'] and out['still_off_record'] is False
    assert not any(off_record.is_off_record(r) for r in env.srv._load_agent_log('offrec'))


def test_undo_after_a_resume_that_already_finished_finds_it_through_its_row(env):
    _seed(env, _normal_row())
    result = _forget(env)
    env.srv._bp_agent._log_agent_completion_body(
        {'project_id': 'offrec', 'session_id': 'mcsess-resumed', 'incognito': False,
         'status': 'completed', 'task': 'more kestrel work', 'provider': 'claude',
         'claude_session_id': 'csid-normal-2', '_claude_transcript_history': ['csid-normal-1'],
         'trigger_type': 'manual', 'log_lines': ['more kestrel work done']})
    assert {'mcsess-resumed', 'csid-normal-2'} <= set(off_record.snapshot())

    conversation_forget.undo(env.project, result['forget_id'], data_dir=env.srv.DATA_DIR,
                             rows=env.srv._load_agent_log('offrec'),
                             update_agent_log=env.srv._bp_agent._update_agent_log)

    assert off_record.snapshot() == {}
    assert not any(off_record.is_off_record(r) for r in env.srv._load_agent_log('offrec'))


# ── finding 9: a new transcript id while the registry is unreadable ─────────

def test_new_transcript_id_is_marked_even_while_the_registry_is_unreadable(env):
    _seed(env, _normal_row())
    _forget(env)
    good = env.registry.read_text(encoding='utf-8')
    env.registry.write_text('{ not json', encoding='utf-8')
    session = {'project_id': 'offrec', 'session_id': 'mcsess000002', 'incognito': False,
               'claude_session_id': 'csid-normal-2',
               '_claude_transcript_history': ['csid-normal-1']}

    off_record.note_session_ids(session, env.srv._load_agent_log)

    assert session['off_record'] is True
    env.registry.write_text(good, encoding='utf-8')            # the file is repaired
    assert 'csid-normal-2' in off_record.snapshot()


def test_an_ordinary_chat_is_not_marked_while_the_registry_is_unreadable_but_rows_answer(env):
    _seed(env, _normal_row())
    env.registry.parent.mkdir(parents=True, exist_ok=True)
    env.registry.write_text('{ not json', encoding='utf-8')
    session = {'project_id': 'offrec', 'session_id': 'mcsess000002', 'incognito': False,
               'claude_session_id': 'csid-normal-1'}
    off_record.note_session_ids(session, env.srv._load_agent_log)
    assert 'off_record' not in session
    env.registry.write_text('{}', encoding='utf-8')
    assert off_record.snapshot() == {}


def test_with_no_registry_and_no_rows_to_ask_the_new_id_is_marked(env):
    env.registry.parent.mkdir(parents=True, exist_ok=True)
    env.registry.write_text('{ not json', encoding='utf-8')
    session = {'project_id': 'offrec', 'session_id': 'mcsess000007', 'incognito': False,
               'claude_session_id': 'csid-unknown-1'}
    off_record.note_session_ids(session)
    env.registry.write_text('{}', encoding='utf-8')
    assert 'csid-unknown-1' in off_record.snapshot()
