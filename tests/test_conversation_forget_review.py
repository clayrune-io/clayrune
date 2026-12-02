"""Regression tests for the pre-merge review of "Forget this conversation"
(2026-12-01). The off-the-record half is in test_off_record_review.py.

  3  a backup restore (or a rolled-back restore point) puts a forgotten
     conversation back: the registry is not in the backup, and nothing
     re-applies the forget
  5  Forget leaves the Distiller artifacts built from the conversation
  8  Undo after a resume, through the route
"""
import json
import zipfile
from pathlib import Path

from mc import (agent_runtime, backup as bk, conversation_forget,
                conversation_forget_artifacts, incognito_registry, off_record,
                off_record_repair)
from tests.test_conversation_forget import (  # noqa: F401  (env is a fixture)
    OTHER, TARGET, UI, env, _forget, _note, _snapshot, _undo)


# ── finding 5: Distiller artifacts ──────────────────────────────────────────

def _artifact(root, bucket, scope, name, kind, sessions, body='what was learned\n'):
    d = root / bucket / scope / name if scope else root / bucket / name
    d.mkdir(parents=True, exist_ok=True)
    ids = ', '.join(f'"{s}"' for s in sessions)
    text = (f'---\nkind: "{kind.lower()}"\nname: "{name}"\n'
            f'evidence_session_ids: [{ids}]\nprovenance: "distilled"\norigin: "interactive"\n'
            f'source_session: "{sessions[0]}"\ncreated_at: "2026-12-01T00:00:00Z"\n---\n\n# {name}\n\n{body}')
    (d / f'{kind}.md').write_bytes(text.encode('utf-8'))
    return d


def _tree(d):
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob('*')) if p.is_file()}


def test_forget_moves_proposed_artifacts_and_only_lists_promoted_skills(env, tmp_path):
    root = conversation_forget_artifacts.skills_root()
    assert root == tmp_path / 'skills_root'           # never the real data/skills
    mine = _artifact(root, '_proposed', 'forgetp', '2026-12-01-osprey-exploration',
                     'EXPLORATION', ['mcsess-target'])
    (mine / 'evidence').mkdir()
    (mine / 'evidence' / 'trace.txt').write_bytes(b'osprey trace\n')
    shared = _artifact(root, '_proposed', 'forgetp', '2026-12-01-shared-skill',
                       'SKILL', ['mcsess-other', 'mcsess-target'])
    theirs = _artifact(root, '_proposed', 'forgetp', '2026-11-20-heron-exploration',
                       'EXPLORATION', ['mcsess-other'])
    bucket = _artifact(root, '_promoted', '', 'preference-osprey', 'PREFERENCE', ['mcsess-target'])
    installed = tmp_path / 'home_skills' / 'osprey-cache-tuning'
    installed.mkdir(parents=True)
    (installed / 'SKILL.md').write_bytes(
        b'---\nname: osprey-cache-tuning\ndescription: d\n---\n\n## Evidence\n'
        b'- Session mcsess-target (2026-12-01T00:00:00Z): "tune the osprey cache"\n')
    before = {d: _tree(d) for d in (mine, shared, theirs, bucket, installed)}

    res = _forget(env)

    assert res['artifacts_moved'] == ['_proposed/forgetp/2026-12-01-osprey-exploration',
                                      '_proposed/forgetp/2026-12-01-shared-skill']
    assert not mine.exists() and not shared.exists()  # gone from where the read-floor looks
    assert _tree(theirs) == before[theirs]
    archive = conversation_forget.archive_root('forgetp') / res['forget_id'] / 'artifacts'
    assert _tree(archive / '000-2026-12-01-osprey-exploration') == before[mine]
    # Promoted skills are never touched: a person installed them.
    assert _tree(bucket) == before[bucket] and _tree(installed) == before[installed]
    assert sorted(res['promoted_review']) == sorted([str(bucket / 'PREFERENCE.md'),
                                                     str(installed / 'SKILL.md')])

    out = _undo(env, res['forget_id'])
    assert sorted(out['artifacts_restored']) == res['artifacts_moved']
    assert out['artifact_conflicts'] == []
    assert _tree(mine) == before[mine] and _tree(shared) == before[shared]   # byte-for-byte


def test_forget_with_no_distiller_output_reports_nothing_moved(env):
    res = _forget(env)
    assert res['artifacts_moved'] == [] and res['promoted_review'] == []


def test_artifact_evidence_is_read_from_the_frontmatter_only(env, tmp_path):
    root = conversation_forget_artifacts.skills_root()
    body_only = _artifact(root, '_proposed', 'forgetp', 'mentions-it', 'EXPLORATION',
                          ['mcsess-other'], body='this text mentions mcsess-target in passing\n')
    assert conversation_forget_artifacts.find_proposed(['mcsess-target'], root) == []
    assert conversation_forget_artifacts.find_proposed(['mcsess-other'], root) == [body_only]
    assert conversation_forget_artifacts.evidence_ids(
        '---\nevidence_session_ids: ["171dc6e954a5", "8758d1e1310c"]\n'
        'source_session: "171dc6e954a5"\n---\nbody') == {'171dc6e954a5', '8758d1e1310c'}


# ── finding 3: a restore must not put a forgotten conversation back ─────────

def test_a_restore_from_before_the_forget_is_forgotten_again(env, tmp_path):
    import mc.memory as m
    root = conversation_forget_artifacts.skills_root()
    artifact = _artifact(root, '_proposed', 'forgetp', '2026-12-01-osprey-exploration',
                         'EXPLORATION', ['mcsess-target'])
    artifact_before = _tree(artifact)
    files_before = {p: p.read_bytes() for p in env.files}
    rows_before = json.loads(json.dumps(env.srv._load_agent_log('forgetp')))
    res = _forget(env)

    # The restore: pre-forget memory files, notes, artifact and agent log come
    # back, and the registry is gone with the machine it was on.
    for path, data in files_before.items():
        path.write_bytes(data)
    _artifact(root, '_proposed', 'forgetp', '2026-12-01-osprey-exploration',
              'EXPLORATION', ['mcsess-target'])
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: log.__setitem__(
        slice(None), json.loads(json.dumps(rows_before))))
    (env.home / 'incognito_sessions.json').unlink()
    incognito_registry._pending.clear()
    incognito_registry._last_good.clear()            # another machine: nothing remembers
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') != []      # the restore really undid it

    out = off_record_repair.after_restore('test restore')

    assert out['tombstones'] == {'tombstones': 1, 'changed': 1, 'failed': []}
    assert agent_runtime.is_transcript_incognito(TARGET)
    assert agent_runtime.is_transcript_incognito('mcsess-target')
    rows = env.srv._load_agent_log('forgetp')
    assert all(r.get('off_record') for r in rows if r['session_id'] == 'mcsess-target')
    assert not any(r.get('off_record') for r in rows if r['session_id'] == 'mcsess-other')
    log = m._get_session_log_path(env.project).read_text(encoding='utf-8')
    assert 'osprey' not in log and 'heron migration planned' in log
    assert not (env.mem_dir / 'discovery_osprey_cache.md').exists()
    assert not artifact.exists()
    assert env.fts.cold_search(env.project, 'osprey') == []
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') == []

    again = off_record_repair.after_restore('test restore')    # nothing came back: no-op
    assert again['tombstones']['changed'] == 0 and again['marks']['marked'] == 0

    # Undo still puts everything back, the artifact included.
    undone = _undo(env, res['forget_id'])
    assert {p: p.read_bytes() for p in env.files} == files_before
    assert undone['notes_restored'] == ['discovery_osprey_cache.md']
    assert _tree(artifact) == artifact_before
    assert off_record.snapshot() == {}
    assert off_record_repair.after_restore('after undo')['tombstones']['tombstones'] == 0


def test_an_undone_forget_is_not_applied_again_by_a_restore(env):
    before = _snapshot(env)
    res = _forget(env)
    _undo(env, res['forget_id'])
    out = off_record_repair.after_restore('test restore')
    assert out['tombstones']['tombstones'] == 0 and out['marks']['marked'] == 0
    assert _snapshot(env) == before
    assert conversation_forget.reapply(
        env.project, res['forget_id'], rows=env.srv._load_agent_log('forgetp')) == {
            'forget_id': res['forget_id'], 'skipped': 'undone'}


def test_backup_carries_the_registry_and_a_restore_merges_it(tmp_path, monkeypatch):
    root, home, clayrune = tmp_path / 'repo', tmp_path / 'home', tmp_path / 'clayrune'
    (root / 'data' / 'projects').mkdir(parents=True)
    (home / '.claude').mkdir(parents=True)
    for key, value in (('MC_DATA_DIR', root), ('USERPROFILE', home), ('HOME', home),
                       ('CLAYRUNE_HOME', clayrune)):
        monkeypatch.setenv(key, str(value))
    incognito_registry._pending.clear()
    registry = off_record.registry_path()
    assert registry == clayrune / 'incognito_sessions.json'
    off_record.mark(['backed-up-1'])
    stamp = off_record.snapshot()['backed-up-1']

    archive = Path(bk.create_backup(dest_dir=tmp_path / 'out')['path'])
    member = 'records/off-record/incognito_sessions.json'
    with zipfile.ZipFile(archive) as zf:
        assert json.loads(zf.read(member)) == {'backed-up-1': stamp}
        assert json.loads(zf.read('manifest.json'))['files'][member]['category'] == 'records'

    # A conversation forgotten AFTER the backup stays marked through a restore.
    off_record.mark(['forgotten-later-1'])
    report = bk.restore_backup(archive)
    assert not report['per_category']['records']['errors']
    assert report['off_record_marks_merged'] == 0
    assert set(off_record.snapshot()) == {'backed-up-1', 'forgotten-later-1'}

    # A machine that lost the registry gets the archived marks back.
    registry.unlink()
    incognito_registry._pending.clear()
    incognito_registry._last_good.clear()            # a new process on that machine
    report = bk.restore_backup(archive)
    assert report['off_record_marks_merged'] == 1
    assert off_record.snapshot() == {'backed-up-1': stamp}

    # An unreadable live registry is left in place and the restore says so.
    registry.write_text('{ not json', encoding='utf-8')
    report = bk.restore_backup(archive)
    assert any('off-the-record registry not merged' in e
               for e in report['per_category']['records']['errors'])
    assert registry.read_text(encoding='utf-8') == '{ not json'
    incognito_registry._pending.clear()


# ── routes ──────────────────────────────────────────────────────────────────

def test_route_forget_stamps_the_rows_and_undo_after_a_resume_clears_everything(env):
    r = env.client.post(f'/api/project/forgetp/conversation/{TARGET}/forget',
                        json={'confirm': True}, headers=UI)
    assert r.status_code == 200
    forget_id = r.get_json()['forget_id']
    rows = env.srv._load_agent_log('forgetp')
    assert all(row.get('off_record') for row in rows if row['session_id'] == 'mcsess-target')

    resumed = {'project_id': 'forgetp', 'session_id': 'mcsess-resumed', 'status': 'idle',
               'claude_session_id': TARGET, 'incognito': False}
    env.srv._bp_agent.agent_sessions['mcsess-resumed'] = resumed
    try:
        off_record.note_session_ids(resumed, env.srv._load_agent_log)
        assert off_record.is_off_record(resumed)

        undo = env.client.post(f'/api/project/forgetp/conversations/forgotten/{forget_id}/undo',
                               headers=UI)
        assert undo.status_code == 200
        assert 'mcsess-resumed' in undo.get_json()['ids_unmarked']
        assert not off_record.is_off_record(resumed)
        assert off_record.snapshot() == {}
        assert not any(row.get('off_record') for row in env.srv._load_agent_log('forgetp'))
        state = env.client.get(f'/api/project/forgetp/conversation/{TARGET}/memory-state',
                               headers=UI).get_json()
        assert state['off_record'] is False and state['forgotten'] is None
    finally:
        env.srv._bp_agent.agent_sessions.pop('mcsess-resumed', None)


def test_route_keep_on_record_clears_a_row_marker_with_no_forget_record(env):
    """Marks merged from a backup have no forget record to undo: "Keep on the
    record" is the way back, and the rows must stop saying so themselves."""
    update = env.srv._bp_agent._update_agent_log
    off_record.mark([TARGET, 'mcsess-target'])
    off_record.set_row_marker(update, 'forgetp', [TARGET], True)
    state_url = f'/api/project/forgetp/conversation/{TARGET}/memory-state'
    assert env.client.get(state_url, headers=UI).get_json()['off_record'] is True

    r = env.client.post(f'/api/project/forgetp/conversation/{TARGET}/keep-on-record', headers=UI)
    assert r.status_code == 200
    assert not any(row.get('off_record') for row in env.srv._load_agent_log('forgetp'))
    assert off_record_repair.rebuild_marks()['marked'] == 0      # nothing re-marks it
    assert env.client.get(state_url, headers=UI).get_json()['off_record'] is False
