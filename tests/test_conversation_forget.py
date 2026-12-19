"""Forget this conversation / Undo forget / Keep on the record (2026-12-01).

Forget marks the conversation off the record, purges its cold-index rows,
removes the session-log lines attributable to it, and MOVES the notes sourced
only from it to an archive outside the memory dir. Nothing is deleted, the
transcript is never touched, and Undo restores every byte.
"""
import importlib
import json
from types import SimpleNamespace

import pytest

from mc import agent_runtime, conversation_forget, incognito_registry, off_record

TARGET, OTHER = 'csid-target-1', 'csid-other-1'
UI = {'Origin': 'http://localhost:5199'}   # a real browser fetch always carries one

SESSION_LOG = (
    "## Session Log\n"
    "- [2026-11-20] **Plan the heron migration** — heron migration planned\n"
    "- [2026-12-01] **Tune the osprey cache** — osprey cache tuned to 40ms\n"
    "- [2026-12-01] **Shared standup title** — a line two chats could have written\n"
    "- [2026-12-01] **Tune the osprey cache** _(live)_ — second osprey entry\n"
    "<!-- clayrune:wm:mcsess-target {\"session_id\":\"mcsess-target\",\"running_summary\":\"osprey\"} -->\n"
    "- [2026-12-01] **Unrelated wren work** — wren work finished\n"
)
ARCHIVE = (
    "# Archive\n"
    "- [2026-12-01] **Tune the osprey cache** — an older osprey line already archived\n"
    "- [2026-10-01] **Tune the osprey cache** — same title, two months earlier, not this chat\n"
)
MEMORY = (
    "# Index\n\n"
    "- [Osprey cache](discovery_osprey_cache.md) — tuned to 40ms\n"
    "- [Heron plan](project_heron.md) — migration plan\n"
    "- [Shared note](shared_note.md) — two sessions\n"
)


def _note(origin, by='', body='body text\n'):
    generated = f"generated:\n  by: {by}\n  at: 2026-12-01T00:00:00Z\n" if by else ''
    return (f"---\nname: n\ndescription: d\nmetadata:\n  type: project\n"
            f"  originSessionId: {origin}\n{generated}---\n{body}")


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


@pytest.fixture
def env(tmp_data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    incognito_registry._pending.clear()
    srv = importlib.import_module('server')
    importlib.reload(srv)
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
    # The routes are human-only (browser Origin + OS attribution to a managed
    # agent). pytest itself runs under an agent here, so pin attribution to
    # "not a managed agent": UI = a person, no Origin = an agent's curl.
    from mc import caller_attribution as ca
    monkeypatch.setattr(ca, 'attribute_caller',
                        lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED))
    project_path = tmp_path / 'proj'
    project_path.mkdir()
    project = {'id': 'forgetp', 'name': 'Forget P', 'project_path': str(project_path)}
    srv.save_project('forgetp', project)
    tdir = fake_home / agent_runtime.ClaudeRuntime._encode_project_path(str(project_path))
    tdir.mkdir(parents=True, exist_ok=True)
    _transcript(tdir, TARGET, [('user', 'tune the osprey cache please'),
                               ('assistant', 'the osprey cache now answers in 40ms')])
    _transcript(tdir, OTHER, [('user', 'plan the heron migration'),
                              ('assistant', 'the heron migration plan is ready')])

    mem_path = m._get_memory_path(project)
    mem_dir = mem_path.parent
    mem_dir.mkdir(parents=True, exist_ok=True)
    files = {
        mem_path: MEMORY,
        m._get_session_log_path(project): SESSION_LOG,
        m._get_archive_path(project): ARCHIVE,
        mem_dir / 'discovery_osprey_cache.md': _note(TARGET, by='scribe:mcsess-target'),
        mem_dir / 'shared_note.md': _note(TARGET, by='scribe:mcsess-other'),
        mem_dir / 'project_heron.md': _note(OTHER),
        mem_dir / 'hand_written.md': "no frontmatter, mentions csid-target-1 in the body\n",
    }
    for path, text in files.items():
        path.write_bytes(text.encode('utf-8'))

    rows = [
        {'ts': '2026-12-01T12:00:00Z', 'started_at': '2026-12-01T11:00:00Z',
         'task': 'Tune the osprey cache', 'summary': 'the osprey cache now answers in 40ms',
         'status': 'completed', 'session_id': 'mcsess-target', 'claude_session_id': TARGET,
         'claude_session_ids': [TARGET], 'provider': 'claude', 'scribed': True},
        {'ts': '2026-12-01T13:00:00Z', 'started_at': '2026-12-01T12:30:00Z',
         'task': 'Shared standup title', 'summary': 'standup notes for the osprey chat',
         'status': 'completed', 'session_id': 'mcsess-target', 'claude_session_id': TARGET,
         'claude_session_ids': [TARGET], 'provider': 'claude', 'scribed': True},
        {'ts': '2026-12-01T14:00:00Z', 'started_at': '2026-12-01T13:30:00Z',
         'task': 'Shared standup title', 'summary': 'standup notes for a different chat',
         'status': 'completed', 'session_id': 'mcsess-other', 'claude_session_id': OTHER,
         'claude_session_ids': [OTHER], 'provider': 'claude', 'scribed': True},
        {'ts': '2026-11-20T10:00:00Z', 'started_at': '2026-11-20T09:00:00Z',
         'task': 'Plan the heron migration', 'summary': 'the heron migration plan is ready',
         'status': 'completed', 'session_id': 'mcsess-other', 'claude_session_id': OTHER,
         'claude_session_ids': [OTHER], 'provider': 'claude', 'scribed': True},
    ]

    def put(log):
        log.extend(rows)
    srv._bp_agent._update_agent_log('forgetp', put)

    import mc.memory_fts as fts
    fts.build_index(project, data_dir=srv.DATA_DIR)
    yield SimpleNamespace(srv=srv, project=project, tdir=tdir, mem_dir=mem_dir, fts=fts,
                          files=list(files), home=tmp_path / '.clayrune',
                          client=srv.app.test_client())
    incognito_registry._pending.clear()


def _snapshot(env):
    return {p.name: p.read_bytes() for p in env.files if p.exists()}


def _forget(env):
    return conversation_forget.forget(env.project, TARGET,
                                      rows=env.srv._load_agent_log('forgetp'),
                                      live_sessions=[],       # listed: nothing is running
                                      update_agent_log=env.srv._bp_agent._update_agent_log)


def _undo(env, forget_id, live=()):
    return conversation_forget.undo(env.project, forget_id, data_dir=env.srv.DATA_DIR,
                                    rows=env.srv._load_agent_log('forgetp'), live_sessions=live,
                                    update_agent_log=env.srv._bp_agent._update_agent_log)


def test_forget_marks_purges_and_moves_only_what_is_this_chats(env):
    transcript_before = (env.tdir / f'{TARGET}.jsonl').read_bytes()
    assert env.fts.cold_search(env.project, 'osprey') != []

    res = _forget(env)

    # (a) every id of the conversation is marked; nothing else is.
    assert agent_runtime.is_transcript_incognito(TARGET)
    assert agent_runtime.is_transcript_incognito('mcsess-target')
    assert not agent_runtime.is_transcript_incognito(OTHER)

    # (b) its rows are out of the cold index, and stay out after a rebuild.
    assert res['fts_rows_removed'] > 0
    assert env.fts.cold_search(env.project, 'osprey') == []
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') == []
    assert env.fts.cold_search(env.project, 'heron') != []

    # (c) only its own log lines (and its watermark) are gone.
    import mc.memory as m
    log = m._get_session_log_path(env.project).read_text(encoding='utf-8')
    assert 'osprey' not in log and 'clayrune:wm:mcsess-target' not in log
    assert 'heron migration planned' in log and 'wren work finished' in log
    assert 'Shared standup title' in log            # ambiguous: left, and reported
    assert [f['line'] for f in res['flagged_log_lines']] == [
        '- [2026-12-01] **Shared standup title** — a line two chats could have written']
    archive = m._get_archive_path(env.project).read_text(encoding='utf-8')
    assert 'already archived' not in archive
    assert 'two months earlier' in archive          # same title, outside this chat's dates
    assert res['log_lines_removed'] == 4

    # (d) the single-provenance note moved OUT of the memory dir; the rest stayed.
    assert res['notes_moved'] == ['discovery_osprey_cache.md']
    assert not (env.mem_dir / 'discovery_osprey_cache.md').exists()
    archived = (conversation_forget.archive_root('forgetp') / res['forget_id']
                / 'notes' / 'discovery_osprey_cache.md')
    assert archived.read_bytes() == _note(TARGET, by='scribe:mcsess-target').encode('utf-8')
    assert env.mem_dir not in archived.parents
    assert res['mixed_notes'] == [{'file': 'shared_note.md', 'other_sessions': ['mcsess-other']}]
    assert (env.mem_dir / 'shared_note.md').exists()
    assert (env.mem_dir / 'project_heron.md').exists()
    assert (env.mem_dir / 'hand_written.md').exists()   # a body mention is not provenance
    index = m._get_memory_path(env.project).read_text(encoding='utf-8')
    assert 'discovery_osprey_cache.md' not in index and 'project_heron.md' in index
    assert res['pointers_removed'] == 1

    # The transcript itself is never touched.
    assert (env.tdir / f'{TARGET}.jsonl').read_bytes() == transcript_before


def test_undo_restores_every_byte_and_unmarks(env):
    before = _snapshot(env)
    res = _forget(env)
    assert _snapshot(env) != before

    assert all(r.get('off_record') for r in env.srv._load_agent_log('forgetp')
               if r['session_id'] == 'mcsess-target')   # the rows say it themselves
    out = _undo(env, res['forget_id'])

    assert _snapshot(env) == before                 # byte-for-byte, every file
    assert not any(r.get('off_record') for r in env.srv._load_agent_log('forgetp'))
    assert out['notes_restored'] == ['discovery_osprey_cache.md']
    assert out['files_merged'] == [] and out['note_conflicts'] == []
    assert not agent_runtime.is_transcript_incognito(TARGET)
    assert not agent_runtime.is_transcript_incognito('mcsess-target')
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') != []     # searchable again
    with pytest.raises(conversation_forget.ForgetError):
        conversation_forget.undo(env.project, res['forget_id'])  # once only


def test_undo_keeps_a_mark_the_forget_did_not_make(env):
    """An incognito chat was already marked. Forget, then Undo, must leave it
    off the record: Undo removes only the marks Forget itself added."""
    off_record.mark([TARGET])
    res = _forget(env)
    out = _undo(env, res['forget_id'])
    assert out['still_off_record'] is True
    assert agent_runtime.is_transcript_incognito(TARGET)
    assert not agent_runtime.is_transcript_incognito('mcsess-target')


def test_undo_after_memory_changed_reinserts_lines_and_keeps_the_new_ones(env):
    import mc.memory as m
    res = _forget(env)
    log_path = m._get_session_log_path(env.project)
    log_path.write_bytes(log_path.read_bytes()
                         + "- [2026-12-02] **Later finch work** — written after the forget\n".encode('utf-8'))
    (env.mem_dir / 'discovery_osprey_cache.md').write_text('a newer note took the name', encoding='utf-8')

    out = conversation_forget.undo(env.project, res['forget_id'], data_dir=env.srv.DATA_DIR)

    log = log_path.read_text(encoding='utf-8').splitlines()
    assert 'SESSION_LOG.md' in out['files_merged']
    assert "- [2026-12-02] **Later finch work** — written after the forget" in log
    tuned = "- [2026-12-01] **Tune the osprey cache** — osprey cache tuned to 40ms"
    assert log.index(tuned) == log.index("- [2026-11-20] **Plan the heron migration** — heron migration planned") + 1
    assert sum('osprey' in ln for ln in log) == 3
    # The newer note is not overwritten; the old one stays in the archive.
    assert out['note_conflicts'] == ['discovery_osprey_cache.md']
    assert (env.mem_dir / 'discovery_osprey_cache.md').read_text(encoding='utf-8') == 'a newer note took the name'


def test_unreadable_registry_forgets_nothing(env):
    before = _snapshot(env)
    reg = env.home / 'incognito_sessions.json'
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text('{ not json', encoding='utf-8')
    with pytest.raises(conversation_forget.ForgetError):
        _forget(env)
    assert _snapshot(env) == before
    assert not conversation_forget.archive_root('forgetp').exists()


def test_note_provenance_reads_origin_and_generated_by_only(env):
    assert conversation_forget.note_sessions(_note('abc', by='scribe:def')) == ['abc', 'def']
    assert conversation_forget.note_sessions(_note('abc', by='backlog:1234abcd')) == ['abc']
    assert conversation_forget.note_sessions(_note('abc', by='docs_artifact')) == ['abc']
    assert conversation_forget.note_sessions(_note('abc', by='aca62668a0ab')) == ['abc', 'aca62668a0ab']
    assert conversation_forget.note_sessions('plain text naming abc') == []


# ── routes ──────────────────────────────────────────────────────────────────

def test_route_forget_needs_confirm_then_lists_what_was_pulled(env):
    url = f'/api/project/forgetp/conversation/{TARGET}/forget'
    assert env.client.post(url, json={}, headers=UI).status_code == 400
    assert (env.mem_dir / 'discovery_osprey_cache.md').exists()

    r = env.client.post(url, json={'confirm': True}, headers=UI)
    assert r.status_code == 200
    body = r.get_json()
    assert body['ok'] is True and body['notes_moved'] == ['discovery_osprey_cache.md']
    assert body['mixed_notes'][0]['file'] == 'shared_note.md'

    state = env.client.get(f'/api/project/forgetp/conversation/{TARGET}/memory-state',
                           headers=UI).get_json()
    assert state['off_record'] is True and state['forgotten']['forget_id'] == body['forget_id']
    assert env.client.post(url, json={'confirm': True}, headers=UI).status_code == 409   # already forgotten

    listed = {c['claude_session_id']: c for c in
              env.client.get('/api/project/forgetp/conversations?limit=20', headers=UI).get_json()}
    assert listed[TARGET]['off_record'] is True      # still in the list, badged
    assert listed[OTHER]['off_record'] is False

    undo = env.client.post(f"/api/project/forgetp/conversations/forgotten/{body['forget_id']}/undo",
                           headers=UI)
    assert undo.status_code == 200 and undo.get_json()['notes_restored'] == ['discovery_osprey_cache.md']
    state = env.client.get(f'/api/project/forgetp/conversation/{TARGET}/memory-state',
                           headers=UI).get_json()
    assert state['off_record'] is False and state['forgotten'] is None


def test_routes_refuse_an_agent_caller(env):
    # No Origin header: what an agent's Bash curl looks like.
    for url in (f'/api/project/forgetp/conversation/{TARGET}/forget',
                f'/api/project/forgetp/conversation/{TARGET}/keep-on-record',
                '/api/project/forgetp/conversations/forgotten/20261201T000000-abcdef/undo'):
        r = env.client.post(url, json={'confirm': True})
        assert r.status_code == 403 and r.get_json()['error'] == 'human_only'
    assert (env.mem_dir / 'discovery_osprey_cache.md').exists()
    assert not agent_runtime.is_transcript_incognito(TARGET)


def test_route_keep_on_record_unmarks_and_clears_the_launch_shape(env):
    session = {'project_id': 'forgetp', 'session_id': 'mcsess-private', 'incognito': True,
               'status': 'completed', 'task': 'the private bittern question',
               'claude_session_id': 'csid-private-1', 'provider': 'claude',
               'log_lines': ['the bittern answer']}
    env.srv._bp_agent._log_agent_completion_body(session)
    assert off_record.is_off_record(env.srv._load_agent_log('forgetp')[0])
    url = '/api/project/forgetp/conversation/csid-private-1/keep-on-record'

    # A live session re-marks itself every turn, so it has to be stopped first.
    env.srv._bp_agent.agent_sessions['mcsess-private'] = dict(session, status='idle')
    assert env.client.post(url, headers=UI).status_code == 409
    assert agent_runtime.is_transcript_incognito('csid-private-1')
    env.srv._bp_agent.agent_sessions.pop('mcsess-private')

    r = env.client.post(url, headers=UI)
    assert r.status_code == 200
    assert set(r.get_json()['ids_unmarked']) == {'csid-private-1', 'mcsess-private'}
    row = next(r for r in env.srv._load_agent_log('forgetp') if r['session_id'] == 'mcsess-private')
    assert row['incognito'] is False and row['scribed'] is False
    assert not off_record.is_off_record(row)         # the Scribe reconciler may take it now
    assert off_record.resume_keeps_incognito('csid-private-1', [row]) is False


def test_forget_takes_the_outcome_record_with_it_and_undo_returns_it(env, tmp_path, monkeypatch):
    from mc import learning_outcomes_store as outcomes
    monkeypatch.setattr(outcomes, 'ROOT', tmp_path / 'learning')
    for sid, csid in (('mcsess-target', TARGET), ('mcsess-other', OTHER)):
        outcomes.append('forgetp', {'type': 'session', 'session_id': sid, 'ids': [sid, csid]})
        outcomes.record_human_send('forgetp', sid, '2026-12-01T00:00:00+00:00')

    res = _forget(env)

    assert [r['session_id'] for r in outcomes.read('forgetp')] == ['mcsess-other']
    assert outcomes.human_sends('forgetp', ['mcsess-target']) == 0
    assert res['outcome_lines_removed'] == 2 and res['outcomes_error'] == ''
    out = _undo(env, res['forget_id'])
    assert out['outcome_lines_restored'] == 2
    assert outcomes.human_sends('forgetp', ['mcsess-target']) == 1
    assert {r['session_id'] for r in outcomes.read('forgetp')} == {'mcsess-target', 'mcsess-other'}
