"""Off the record, not gone (2026-12-01).

An incognito chat keeps ONE listing row in the agent log so it stays in the
rail and can be reopened. That row, and the transcript it names, must never
reach memory. One test per reader that ingests agent-log rows or transcripts,
plus the restart and unreadable-registry cases.

Every test keys off the durable registry (~/.clayrune/incognito_sessions.json,
redirected by CLAYRUNE_HOME), never an in-memory flag.
"""
import importlib
import json
from types import SimpleNamespace

import pytest

from mc import agent_runtime, incognito_registry, off_record

# What a dashboard fetch carries. The bare test client is read as an agent's
# curl, and an agent caller is not shown off-the-record chats.
DASHBOARD = {'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}


def _server(tmp_data_dir):
    srv = importlib.import_module('server')
    importlib.reload(srv)
    return srv


@pytest.fixture
def env(tmp_data_dir, tmp_path, monkeypatch):
    """A reloaded server, an isolated registry and an isolated transcript tree."""
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    incognito_registry._pending.clear()
    srv = _server(tmp_data_dir)
    fake_home = tmp_path / '.claude' / 'projects'
    fake_home.mkdir(parents=True, exist_ok=True)
    import mc.memory as m
    monkeypatch.setattr(m, 'CLAUDE_HOME', fake_home)
    monkeypatch.setattr(agent_runtime, '_CLAUDE_HOME', fake_home)
    # Forget moves Distiller artifacts and lists promoted skills: keep both
    # away from the real data/skills and ~/.claude/skills.
    import mc.distiller as _d
    import mc.skills as _sk
    monkeypatch.setattr(_d, '_skills_root', tmp_path / 'skills_root')
    monkeypatch.setattr(_sk, 'GLOBAL_SKILLS_DIR', tmp_path / 'home_skills')
    project_path = tmp_path / 'proj'
    project_path.mkdir()
    project = {'id': 'offrec', 'name': 'Off Rec', 'project_path': str(project_path)}
    srv.save_project('offrec', project)
    tdir = fake_home / agent_runtime.ClaudeRuntime._encode_project_path(str(project_path))
    tdir.mkdir(parents=True)

    yield SimpleNamespace(srv=srv, project=project, tdir=tdir, tmp_path=tmp_path,
                          registry=tmp_path / '.clayrune' / 'incognito_sessions.json')
    incognito_registry._pending.clear()


def _transcript(tdir, session_id, turns):
    lines = []
    for role, text in turns:
        if role == 'user':
            lines.append(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text},
                                     'timestamp': '2026-12-01T00:00:00Z'}))
        else:
            lines.append(json.dumps({'type': 'assistant',
                                     'message': {'content': [{'type': 'text', 'text': text}]},
                                     'timestamp': '2026-12-01T00:00:01Z'}))
    (tdir / f'{session_id}.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def _incognito_session(**over):
    s = {'project_id': 'offrec', 'session_id': 'mcsess000001', 'incognito': True,
         'status': 'completed', 'task': 'the zebrafinch budget question',
         'claude_session_id': 'csid-private-1', 'provider': 'claude',
         'started_at': '2026-12-01T10:00:00Z',
         'log_lines': ['> Ron: the zebrafinch budget question',
                       'The zebrafinch budget is forty units.']}
    s.update(over)
    return s


def _normal_row(**over):
    row = {'ts': '2026-12-01T11:00:00Z', 'task': 'document the kestrel pipeline',
           'status': 'completed', 'summary': 'kestrel pipeline documented in full',
           'session_id': 'mcsess000002', 'claude_session_id': 'csid-normal-1',
           'claude_session_ids': ['csid-normal-1'], 'provider': 'claude',
           'started_at': '2026-12-01T10:30:00Z', 'trigger_type': 'manual', 'scribed': True}
    row.update(over)
    return row


def _seed(env, *rows):
    def put(log):
        for row in rows:
            log.insert(0, dict(row))
    env.srv._bp_agent._update_agent_log('offrec', put)


# ── the row exists ──────────────────────────────────────────────────────────

def test_incognito_completion_writes_one_listing_row_and_marks_every_id(env):
    session = _incognito_session(_claude_transcript_history=['csid-private-0'])
    env.srv._bp_agent._log_agent_completion_body(session)

    log = env.srv._load_agent_log('offrec')
    assert len(log) == 1
    row = log[0]
    assert row['session_id'] == 'mcsess000001'
    assert row['incognito'] is True
    assert row['scribed'] is False
    assert row['task'] == 'the zebrafinch budget question'
    assert set(row['claude_session_ids']) == {'csid-private-0', 'csid-private-1'}
    # No usage, cost or delegation fields ride on the row.
    assert 'usage' not in row and 'cost_usd' not in row and 'delegation_turn' not in row

    registry = json.loads(env.registry.read_text(encoding='utf-8'))
    assert {'mcsess000001', 'csid-private-0', 'csid-private-1'} <= set(registry)

    # A second turn refreshes the same row instead of adding one.
    session['status'] = 'idle'
    env.srv._bp_agent._log_agent_completion_body(session)
    log = env.srv._load_agent_log('offrec')
    assert [r['session_id'] for r in log] == ['mcsess000001']
    assert log[0]['status'] == 'idle'


def test_first_transcript_id_writes_an_interrupted_row_so_a_crash_leaves_a_chat(env):
    session = _incognito_session(claude_session_id='', status='running')
    env.srv._bp_agent._note_claude_sid(session, 'csid-private-9')
    log = env.srv._load_agent_log('offrec')
    assert len(log) == 1
    assert log[0]['status'] == 'interrupted'
    assert log[0]['claude_session_id'] == 'csid-private-9'
    assert log[0]['incognito'] is True
    assert agent_runtime.is_transcript_incognito('csid-private-9')


def test_conversation_list_shows_the_chat_with_the_badge(env):
    _transcript(env.tdir, 'csid-private-1', [('user', 'the zebrafinch budget question'),
                                             ('assistant', 'forty units')])
    _transcript(env.tdir, 'csid-normal-1', [('user', 'document the kestrel pipeline'),
                                            ('assistant', 'done')])
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row())

    rows = env.srv.app.test_client().get('/api/project/offrec/conversations?limit=20',
                                         headers=DASHBOARD).get_json()
    by_csid = {r['claude_session_id']: r for r in rows}
    assert by_csid['csid-private-1']['off_record'] is True
    assert by_csid['csid-private-1']['incognito'] is True
    assert by_csid['csid-private-1']['mc_session_id'] == 'mcsess000001'
    assert by_csid['csid-normal-1']['off_record'] is False


# ── one test per memory reader ──────────────────────────────────────────────

def test_reader_transcript_scan_for_prompts_and_backfill_skips_it(env):
    """`_recent_claude_transcripts` feeds the "Recent conversations" prompt
    block and the agent-log backfill. Default = skip; only the human list opts in."""
    _transcript(env.tdir, 'csid-private-1', [('user', 'the zebrafinch budget question')])
    _transcript(env.tdir, 'csid-normal-1', [('user', 'document the kestrel pipeline')])
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    import mc.memory as m
    pp = env.project['project_path']
    assert {t['session_id'] for t in m._recent_claude_transcripts(pp, limit=10)} == {'csid-normal-1'}
    assert {t['session_id'] for t in m._recent_claude_transcripts(
        pp, limit=10, include_off_record=True)} == {'csid-normal-1', 'csid-private-1'}
    assert env.srv._backfill_agent_log_from_transcripts('offrec', env.project) == 1


def test_reader_prompt_block_for_another_session_never_names_it(env):
    """With no transcript on disk the prompt block falls back to the newest
    agent-log rows. An off-the-record row must not be one of them."""
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row(ts='2026-11-30T09:00:00Z'))
    context = env.srv._bp_agent._build_agent_context(env.project, task='hello')
    assert 'zebrafinch' not in context
    assert 'kestrel' in context


def test_reader_cold_index_skips_the_row_and_the_transcript(env):
    import mc.memory_fts as fts
    _transcript(env.tdir, 'csid-private-1', [
        ('user', 'the zebrafinch budget question'),
        ('assistant', 'the zebrafinch budget is forty units')])
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row())
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'zebrafinch') == []
    assert fts.cold_search(env.project, 'kestrel') != []


def test_reader_startup_scribe_reconciler_skips_it(env, monkeypatch):
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    off_record.mark(['csid-forgotten-1'])
    _seed(env,
          _normal_row(session_id='mcsess000003', claude_session_id='csid-forgotten-1',
                      claude_session_ids=['csid-forgotten-1'], scribed=False,
                      task='the forgotten ordinary chat'),
          _normal_row(session_id='mcsess000004', claude_session_id='csid-control-1',
                      claude_session_ids=['csid-control-1'], scribed=False,
                      task='the control chat'),
          _normal_row())
    seen = []
    monkeypatch.setattr(env.srv, '_write_session_memory',
                        lambda p, sess, *a, **k: seen.append(sess['claude_session_id']) or False)
    env.srv._reconcile_unscribed_sessions()
    assert seen == ['csid-control-1']


def test_reader_scribe_extract_gates_on_the_registry_not_the_flag(env):
    import mc.memory as m
    off_record.mark(['csid-forgotten-1'])
    session = {'project_id': 'offrec', 'session_id': 'mcsess000003', 'incognito': False,
               'claude_session_id': 'csid-forgotten-1', 'log_lines': ['some reply text']}
    assert m._scribe_extract(env.project, session) == (None, 'gated')


def test_reader_completion_memory_write_has_no_fallback_line(env):
    """Scribe refusing is not enough: the completion path then falls back to
    the stdout summary, then to a breadcrumb. A forgotten chat that is
    resumed and finishes must leave no line in the session log at all."""
    import mc.memory as m
    off_record.mark(['csid-forgotten-1'])
    log_path = m._get_session_log_path(env.project)
    before = log_path.read_bytes() if log_path.exists() else None
    session = {'project_id': 'offrec', 'session_id': 'mcsess000003', 'incognito': False,
               'claude_session_id': 'csid-forgotten-1', 'task': 'the forgotten curlew task',
               'log_lines': ['the curlew answer']}
    assert m._write_session_memory(env.project, session, 'completed',
                                   'the curlew answer', '2026-12-01') is False
    assert (log_path.read_bytes() if log_path.exists() else None) == before
    mem = m._get_memory_path(env.project)
    assert not mem.exists() or 'curlew' not in mem.read_text(encoding='utf-8')


def test_reader_checkpointer_gates_on_the_registry_not_the_flag(env, monkeypatch):
    import mc.memory as m
    from mc import state
    monkeypatch.setitem(state.CONFIG, 'scribe_checkpoint_enabled', True)
    monkeypatch.setitem(state.CONFIG, 'scribe_checkpoint_kb', 1)
    off_record.mark(['csid-forgotten-1'])
    session = {'project_id': 'offrec', 'session_id': 'mcsess000003', 'incognito': False,
               'claude_session_id': 'csid-forgotten-1', 'mode': 'B', 'status': 'idle'}
    assert m._maybe_checkpoint(session, force=True) is False


def test_reader_distiller_gates_on_the_registry_not_the_flag(env):
    import mc.distiller as d
    off_record.mark(['csid-forgotten-1'])
    marked = {'incognito': False, 'housekeeping': False, 'session_id': 'mcsess000003',
              'claude_session_id': 'csid-forgotten-1'}
    clean = dict(marked, claude_session_id='csid-normal-1', session_id='mcsess000002')
    assert d._distiller_should_proceed('offrec', 'session_end_extract', session=marked) is False
    assert d._distiller_should_proceed('offrec', 'session_end_extract', session=clean) is True
    assert d._transcript_stem('/x/y/csid-forgotten-1.jsonl') == 'csid-forgotten-1'


def test_reader_automation_miner_never_sees_it(env, monkeypatch):
    from mc.blueprints import automation_routes as ar
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())
    _seed(env, _normal_row())
    mined = []
    monkeypatch.setattr(ar._sugg, 'mine_recurring_manual_tasks',
                        lambda pid, entries, scheduled=(): mined.extend(entries) or [])
    monkeypatch.setattr(ar._sugg, 'prune_project', lambda *a, **k: None)
    monkeypatch.setattr(ar._sugg, 'refresh_project', lambda pid, entries, scheduled=(): mined.extend(entries) or 0)
    ar._refresh('offrec')
    assert mined and all(r['session_id'] == 'mcsess000002' for r in mined)


def test_reader_habit_report_refuses_a_marked_id(env):
    from mc import habit_report
    off_record.mark(['mcsess000003'])
    _seed(env, _normal_row(session_id='mcsess000003'))
    assert habit_report._resolve_session('offrec', 'mcsess000003', None) is None
    assert habit_report._resolve_session('offrec', 'mcsess000002', None) is None  # no row at all
    _seed(env, _normal_row())
    assert habit_report._resolve_session('offrec', 'mcsess000002', None) is not None


# ── restart ─────────────────────────────────────────────────────────────────

def test_restart_keeps_it_off_the_record(env, tmp_data_dir):
    _transcript(env.tdir, 'csid-private-1', [('user', 'the zebrafinch budget question')])
    env.srv._bp_agent._log_agent_completion_body(_incognito_session())

    # "Restart": every in-memory trace is gone; only the two files remain.
    incognito_registry._pending.clear()
    srv = _server(tmp_data_dir)
    srv._bp_agent.agent_sessions.clear()

    rows = srv._load_agent_log('offrec')
    assert off_record.is_off_record(rows[0])
    assert off_record.on_record(rows) == []
    assert agent_runtime.is_transcript_incognito('csid-private-1')
    # A resume that lost the client-side flag still starts incognito.
    assert off_record.resume_keeps_incognito('csid-private-1', rows) is True
    import mc.memory as m
    assert m._recent_claude_transcripts(env.project['project_path'], limit=10) == []
    assert m._scribe_extract(env.project, {'project_id': 'offrec', 'incognito': False,
                                           'claude_session_id': 'csid-private-1'}) == (None, 'gated')


def test_resume_launch_shape_follows_the_row_then_the_registry(env):
    incognito_row = {'session_id': 'a', 'claude_session_id': 'c-inc', 'incognito': True}
    ordinary_row = {'session_id': 'b', 'claude_session_id': 'c-forgotten'}
    off_record.mark(['c-forgotten', 'c-rowless'])
    rows = [incognito_row, ordinary_row]
    assert off_record.resume_keeps_incognito('c-inc', rows) is True
    assert off_record.resume_keeps_incognito('c-forgotten', rows) is False   # forgotten, launches normally…
    assert off_record.id_off_record('c-forgotten') is True                   # …and still is not ingested
    assert off_record.resume_keeps_incognito('c-rowless', rows) is True      # pre-row incognito chat
    assert off_record.resume_keeps_incognito('c-unknown', rows) is False
    assert off_record.resume_keeps_incognito('', rows) is False


def test_new_transcript_of_a_forgotten_ordinary_chat_is_marked_too(env):
    off_record.mark(['csid-forgotten-1'])
    session = {'project_id': 'offrec', 'session_id': 'mcsess000003', 'incognito': False,
               'claude_session_id': 'csid-forgotten-1', 'status': 'running',
               'task': 'the forgotten ordinary chat'}
    env.srv._bp_agent._note_claude_sid(session, 'csid-forgotten-2')
    assert agent_runtime.is_transcript_incognito('csid-forgotten-2')
    assert env.srv._load_agent_log('offrec') == [] or all(
        not r.get('incognito') for r in env.srv._load_agent_log('offrec'))


# ── keep on the record / unmark ─────────────────────────────────────────────

def test_unmark_removes_marks_and_pending_and_reports_what_it_removed(env):
    off_record.mark(['a', 'b'])
    assert off_record.unmark(['a', 'zzz']) == ['a']
    assert not agent_runtime.is_transcript_incognito('a')
    assert agent_runtime.is_transcript_incognito('b')
    # A dropped pending mark must not be written back by the next read.
    assert 'a' not in json.loads(env.registry.read_text(encoding='utf-8'))


# ── fail closed ─────────────────────────────────────────────────────────────

def test_unreadable_registry_fails_closed_for_every_gate(env):
    import mc.memory as m
    import mc.memory_fts as fts
    _transcript(env.tdir, 'csid-normal-1', [('user', 'document the kestrel pipeline'),
                                            ('assistant', 'kestrel pipeline documented')])
    _seed(env, _normal_row())
    env.registry.parent.mkdir(parents=True, exist_ok=True)
    env.registry.write_text('{ this is not json', encoding='utf-8')
    damaged = env.registry.read_bytes()

    row = env.srv._load_agent_log('offrec')[0]
    assert off_record.snapshot() is None
    assert off_record.is_off_record(row) is True
    assert off_record.id_off_record('anything') is True
    assert off_record.on_record([row]) == []
    assert off_record.resume_keeps_incognito('csid-rowless', []) is True
    assert off_record.is_marked(row) is False          # the badge never guesses
    assert m._scribe_extract(env.project, {'project_id': 'offrec', 'incognito': False,
                                           'claude_session_id': 'csid-normal-1'}) == (None, 'gated')
    fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert fts.cold_search(env.project, 'kestrel') == []
    with pytest.raises(OSError):
        off_record.unmark(['csid-normal-1'])
    assert env.registry.read_bytes() == damaged        # left in place, never rewritten
