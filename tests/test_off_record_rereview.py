"""Regression tests for the re-review of off-the-record chats + Forget at
7ea27c11 (2026-12-01). The first review's are in test_off_record_review.py
and test_conversation_forget_review.py.

Every probe that failed in the re-review is here. `test_r*` names follow the
reviewer's probe ids; a probe is verbatim unless its docstring says how it was
adapted and why.

  B1  Forget left the conversation's Distiller signals in the stats sidecar,
      and the Distiller rebuilt the purged artifact from them        (R1, R1b)
  B2  a Forget that lands during the Distiller's extraction call was
      overwritten by the commit that followed                             (R5)
  3   a restore run with the server down was never forgotten again        (R2)
  4   the forget-record GETs handed an agent the forgotten chat's title   (R7)
  5   with no agent-log row, Forget and re-apply left the session-log
      lines and said nothing                                          (R4, R8)
  6   with the registry file lost under a running server, transcript
      readers were open until the next start                    (R3, R3b, x2)
"""
import inspect
import json
import os
import time
from datetime import datetime, timedelta, timezone

from mc import (agent_runtime, conversation_forget, conversation_forget_signals,
                incognito_registry, off_record, off_record_repair)
import pytest

from tests.test_conversation_forget import (  # noqa: F401  (env is a fixture)
    OTHER, TARGET, UI, env, _forget, _transcript, _undo)

AGENT = {}                                             # no Origin: an agent's curl
READER = {'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}   # the dashboard's GET


@pytest.fixture(autouse=True)
def _lessons_on(monkeypatch):
    """These tests cover the skill / preference path (`distiller_write_lessons`)."""
    import mc.distiller as d
    monkeypatch.setattr(d, '_write_lessons', lambda: True)


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def _pref_signal(ts, sid='mcsess-target', **extra):
    return dict({'sid': sid, 'ts': ts, 'scope_tag': 'project', 'unattended': False,
                 'kind': 'preference', 'phrase': 'osprey cache preference',
                 'exact': 'fp-exact-osprey', 'coarse': 'fp-coarse-osprey',
                 'summary': 'wants the osprey cache held at 40ms',
                 'evidence_quote': 'keep the osprey cache at 40ms and tell nobody'}, **extra)


def _seed(signal, proposed_at='', pid='forgetp'):
    import mc.distiller as d
    with d._get_skill_stats_lock(pid):
        stats = d._read_skill_stats_for_update(pid)
        stats['signals'].append(signal)
        if proposed_at:
            stats['outbox'][f"{signal['exact']}:{signal['kind']}"] = {
                'last_proposed_at': proposed_at}
        d._write_skill_stats(pid, stats)


def _stats_text(pid='forgetp'):
    import mc.distiller as d
    return d._skill_stats_path(pid).read_text(encoding='utf-8')


def _drop_rows(env, session_id='mcsess-target'):
    """The conversation's rows age out of the capped agent log."""
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: log.__setitem__(
        slice(None), [r for r in log if r.get('session_id') != session_id]))


# ── B1: the Distiller's stored signals ──────────────────────────────────────

def test_r1_forgotten_signals_do_not_feed_a_new_proposal(env):
    import mc.distiller as d
    ts = _ago(9)        # proposed 9 days ago: past the 7-day dedupe, inside the 30-day window
    _seed(_pref_signal(ts), proposed_at=ts)
    _forget(env)
    candidates = d._aggregate_per_project('forgetp', env.project, [])   # any later session end
    assert 'osprey' not in json.dumps(candidates)


def test_the_seven_day_dedupe_window_is_what_r1_crosses(env):
    """The control for R1: the same signal IS proposed again on day 9 when the
    chat was not forgotten, is not on day 3, and comes back after Undo."""
    import mc.distiller as d
    recent = _ago(3)
    _seed(_pref_signal(recent), proposed_at=recent)
    assert d._aggregate_per_project('forgetp', env.project, []) == []      # dedupe holds
    with d._get_skill_stats_lock('forgetp'):
        stats = d._read_skill_stats_for_update('forgetp')
        stats['signals'][-1]['ts'] = _ago(9)
        stats['outbox']['fp-exact-osprey:preference']['last_proposed_at'] = _ago(9)
        d._write_skill_stats('forgetp', stats)
    lapsed = d._aggregate_per_project('forgetp', env.project, [])
    assert [c['exact'] for c in lapsed] == ['fp-exact-osprey']             # the defect's window
    assert 'tell nobody' in json.dumps(lapsed)

    res = _forget(env)
    assert res['signals_removed'] == 1
    assert d._aggregate_per_project('forgetp', env.project, []) == []

    undone = _undo(env, res['forget_id'])
    assert undone['signals_restored'] == 1
    back = d._aggregate_per_project('forgetp', env.project, [])
    assert [c['exact'] for c in back] == ['fp-exact-osprey']


def test_r1b_forget_leaves_no_signal_text_in_skill_stats(env):
    _seed(_pref_signal(_ago(1)))
    _forget(env)
    assert 'tell nobody' not in _stats_text()


def test_forget_moves_signals_out_of_every_store_and_undo_returns_them(env):
    """Hot file, cold archive and the global stats file; found by the Clayrune
    session id or by the transcript id; another chat's signals stay."""
    import mc.distiller as d
    by_sid = _pref_signal(_ago(1))
    by_csid = _pref_signal(_ago(2), sid='mcsess-aged-out', csid=TARGET,
                           evidence_quote='the osprey secret, by transcript id')
    theirs = _pref_signal(_ago(1), sid='mcsess-other', exact='fp-heron', coarse='fp-heron-c',
                          evidence_quote='heron plans are fine to keep')
    for signal in (by_sid, by_csid, theirs):
        _seed(signal)
    _seed(_pref_signal(_ago(1), evidence_quote='osprey, in the global store'),
          pid=d._GLOBAL_SUPPRESSION_PID)
    cold = conversation_forget_signals._cold_path(d, 'forgetp')
    cold_ours = json.dumps(_pref_signal(_ago(80), evidence_quote='osprey, long archived')) + '\n'
    cold_theirs = json.dumps(dict(theirs, ts=_ago(80))) + '\n'
    cold.write_text(cold_ours + 'not json at all\n' + cold_theirs, encoding='utf-8')
    hot_before = json.loads(_stats_text())['signals']
    global_before = json.loads(_stats_text(d._GLOBAL_SUPPRESSION_PID))['signals']

    res = _forget(env)

    assert res['signals_removed'] == 4 and res['signals_error'] == ''
    assert json.loads(_stats_text())['signals'] == [theirs]
    assert json.loads(_stats_text(d._GLOBAL_SUPPRESSION_PID))['signals'] == []
    assert cold.read_text(encoding='utf-8') == 'not json at all\n' + cold_theirs
    for path in (d._skill_stats_path('forgetp'), d._skill_stats_path(d._GLOBAL_SUPPRESSION_PID), cold):
        text = path.read_text(encoding='utf-8')
        assert not any(quote in text for quote in (
            'tell nobody', 'the osprey secret', 'in the global store', 'long archived'))
    # Nothing was deleted: the forget record holds all four.
    kept = conversation_forget_signals._load(
        conversation_forget._load_manifest('forgetp', res['forget_id'])[0])
    assert len(kept['hot']['forgetp']) == 2 and len(kept['cold']['forgetp']) == 1
    assert len(kept['hot'][d._GLOBAL_SUPPRESSION_PID]) == 1

    # A signal a restore brings back is moved again by the re-application.
    _seed(by_sid)
    out = off_record_repair.after_restore('test restore')
    assert out['tombstones']['changed'] == 1
    assert 'tell nobody' not in _stats_text()

    undone = _undo(env, res['forget_id'])
    assert undone['signals_restored'] == 4
    restored = json.loads(_stats_text())['signals']
    # The other session's signal gained its transcript id at the restore
    # above (`csids`, stamped from its row); nothing else differs.
    core = conversation_forget_signals._core
    assert sorted(json.dumps(core(s)) for s in restored) == sorted(map(json.dumps, hot_before))
    assert json.loads(_stats_text(d._GLOBAL_SUPPRESSION_PID))['signals'] == global_before
    assert cold_ours in cold.read_text(encoding='utf-8')


def test_a_signal_left_behind_is_still_skipped_by_the_distiller(env, monkeypatch):
    """The move can fail (a store unreadable). The Distiller's own filter is
    the second owner: an off-the-record signal feeds no candidate."""
    import mc.distiller as d
    ts = _ago(9)
    _seed(_pref_signal(ts), proposed_at=ts)

    def boom(*a, **k):
        raise OSError('stats store unreadable')
    monkeypatch.setattr(conversation_forget_signals, 'purge', boom)
    res = _forget(env)
    assert res['signals_removed'] == 0 and 'unreadable' in res['signals_error']
    assert 'tell nobody' in _stats_text()                       # still on disk
    assert d._aggregate_per_project('forgetp', env.project, []) == []
    # ... and fails closed with the registry unreadable.
    (env.home / 'incognito_sessions.json').write_text('{not json', encoding='utf-8')
    assert d._aggregate_per_project('forgetp', env.project, []) == []


# ── B2: a Forget during a Distiller model call ──────────────────────────────

def test_r5_forget_during_distiller_extraction_commits_nothing(env, monkeypatch):
    import mc.distiller as d
    sig = dict(_pref_signal(_ago(0)), kind='exploration')
    generated = []

    def slow_model(*a, **k):
        _forget(env)                                # the Forget, mid-call
        return '{}'
    monkeypatch.setattr(d, '_within_cost_cap', lambda *a, **k: True)
    monkeypatch.setattr(d, '_scribe_render_transcript', lambda p: 'osprey ' * 80)
    monkeypatch.setattr(d, '_model_call', slow_model)
    monkeypatch.setattr(d, '_parse_extraction', lambda raw: {'explorations': []})
    monkeypatch.setattr(d, '_normalize_signals', lambda *a, **k: [sig])
    monkeypatch.setattr(d, '_generate_and_write_artifact',
                        lambda pid, project, cand, **k: generated.append(cand))
    monkeypatch.setattr(d, '_update_summary_cache', lambda *a, **k: None)
    monkeypatch.setattr(d, '_distiller_should_proceed', lambda *a, **k: False)
    d._do_extract_aggregate('forgetp', env.project, 'mcsess-target',
                            str(env.tdir / f'{TARGET}.jsonl'), provider='claude')
    assert generated == []
    assert 'tell nobody' not in _stats_text()


def test_the_signal_commit_asks_the_registry_under_the_stats_lock(env):
    """A Forget that lands after the post-call check but before the commit:
    `_commit_signals` drops the session's signals and returns what it kept."""
    import mc.distiller as d
    ours, theirs = _pref_signal(_ago(0)), _pref_signal(_ago(0), sid='mcsess-other', exact='fp-heron')
    by_transcript = _pref_signal(_ago(0), sid='mcsess-unlinked', csid=TARGET)
    _forget(env)
    assert d._commit_signals('forgetp', [ours, by_transcript, theirs]) == [theirs]
    assert json.loads(_stats_text())['signals'] == [theirs]


def test_committed_signals_carry_the_transcript_id(env, monkeypatch):
    """The link Forget follows when the agent-log row is gone."""
    import mc.distiller as d
    monkeypatch.setattr(d, '_within_cost_cap', lambda *a, **k: True)
    monkeypatch.setattr(d, '_scribe_render_transcript', lambda p: 'heron ' * 80)
    monkeypatch.setattr(d, '_model_call', lambda *a, **k: '{}')
    monkeypatch.setattr(d, '_parse_extraction', lambda raw: {'explorations': []})
    monkeypatch.setattr(d, '_normalize_signals', lambda *a, **k: [
        _pref_signal(_ago(0), sid='mcsess-other', exact='fp-heron')])
    monkeypatch.setattr(d, '_generate_and_write_artifact', lambda *a, **k: None)
    monkeypatch.setattr(d, '_update_summary_cache', lambda *a, **k: None)
    d._do_extract_aggregate('forgetp', env.project, 'mcsess-other',
                            str(env.tdir / f'{OTHER}.jsonl'), provider='claude')
    assert [(s['sid'], s['csid']) for s in json.loads(_stats_text())['signals']] == [
        ('mcsess-other', OTHER)]
    assert conversation_forget_signals.linked_ids('forgetp', [OTHER]) == ['mcsess-other']


def _candidate():
    return {'kind': 'preference', 'exact': 'fp-exact-osprey', 'coarse': 'fp-coarse-osprey',
            'scope_tag': 'project', 'evidence_signals': [_pref_signal(_ago(0))]}


def test_a_forget_during_the_render_call_writes_no_artifact(env, monkeypatch, tmp_path):
    import mc.distiller as d
    target = tmp_path / 'skills_root' / '_proposed' / 'forgetp' / 'osprey-pref' / 'PREFERENCE.md'
    forget_mid_call = [False]

    def render(project_id, project, candidate, **k):
        if forget_mid_call[0]:
            _forget(env)                            # the Forget, during the render call
        return 'Prefer the osprey cache at 40ms.\n', target
    monkeypatch.setattr(d, '_distiller_should_proceed', lambda *a, **k: True)
    monkeypatch.setattr(d, '_render_preference', render)
    monkeypatch.setattr(d, '_installed_exact_fingerprints', lambda project: set())

    d._generate_and_write_artifact('forgetp', env.project, _candidate())
    assert target.is_file()                         # the control: on the record, it is written
    target.unlink()
    target.parent.rmdir()
    with d._get_skill_stats_lock('forgetp'):
        stats = d._read_skill_stats_for_update('forgetp')
        stats['outbox'].clear()
        d._write_skill_stats('forgetp', stats)

    forget_mid_call[0] = True
    d._generate_and_write_artifact('forgetp', env.project, _candidate())
    assert not target.exists() and not target.parent.exists()
    stats = json.loads(_stats_text())
    assert 'fp-exact-osprey:preference' not in stats['outbox']
    assert stats['counters'].get('render_refuse_off_record:preference') == 1


# ── item 3: a restore with the server down ──────────────────────────────────

def test_r2_startup_after_an_offline_restore_reapplies_the_forget(env):
    """ADAPTED: the probe called `rebuild_marks()`, which is what the server's
    startup ran at 7ea27c11. Startup now runs `after_restore('startup')`
    (pinned below), so this calls that."""
    import mc.memory as m
    files_before = {p: p.read_bytes() for p in env.files}
    _forget(env)
    for path, data in files_before.items():
        path.write_bytes(data)                      # the restore put the old memory back
    out = off_record_repair.after_restore('startup')
    assert out['tombstones'] == {'tombstones': 1, 'changed': 1, 'failed': []}
    log = m._get_session_log_path(env.project).read_text(encoding='utf-8')
    assert 'osprey cache tuned' not in log
    assert not (env.mem_dir / 'discovery_osprey_cache.md').exists()
    # Every later start is a no-op.
    again = off_record_repair.after_restore('startup')
    assert again['tombstones']['changed'] == 0 and again['marks']['marked'] == 0


def test_server_startup_reapplies_before_anything_reads_a_transcript(env):
    source = inspect.getsource(env.srv._startup_memory_maintenance)
    first_call = source.index("_off_record_repair.after_restore('startup')")
    for later in ('_backfill_all_agent_logs()', '_reconcile_unscribed_sessions()',
                  '_backfill_session_fts_index()'):
        assert first_call < source.index(later)
    assert 'rebuild_marks()' not in source


# ── item 6: the registry file lost under a running server ───────────────────

def _lose_registry(env):
    (env.home / 'incognito_sessions.json').unlink()
    incognito_registry._pending.clear()


def test_r3_registry_lost_while_running_prompt_block_reader(env):
    import mc.memory as m
    _forget(env)
    _lose_registry(env)
    listed = [s['session_id'] for s in m._recent_claude_transcripts(env.project['project_path'], limit=10)]
    assert TARGET not in listed


def test_r3b_registry_lost_while_running_search_index(env):
    _forget(env)
    _lose_registry(env)
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') == []


def test_x2_registry_lost_then_the_transcript_changes_and_the_index_rebuilds(env):
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    _forget(env)
    _lose_registry(env)
    for p in env.tdir.glob('*.jsonl'):
        os.utime(p, (time.time() + 5, time.time() + 5))
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') == []


def test_a_lost_registry_file_is_written_back_with_its_marks(env):
    _forget(env)
    path = env.home / 'incognito_sessions.json'
    before = json.loads(path.read_text(encoding='utf-8'))
    _lose_registry(env)
    assert off_record.snapshot() == before
    assert json.loads(path.read_text(encoding='utf-8')) == before


def test_what_was_unmarked_does_not_come_back_with_a_lost_file(env):
    """Undo and "Keep on the record" shrink what the process remembers too,
    and a new process remembers nothing: a missing file on a fresh install
    still means "nothing is off the record"."""
    res = _forget(env)
    _undo(env, res['forget_id'])
    _lose_registry(env)
    assert off_record.snapshot() == {}
    off_record.mark(['csid-x'])
    incognito_registry._last_good.clear()           # a new process
    _lose_registry(env)
    assert off_record.snapshot() == {}


# ── item 4: who may read a forget record ────────────────────────────────────

def test_r7_forget_record_routes_do_not_hand_an_agent_the_task_text(env):
    _forget(env)
    listing = env.client.get('/api/project/forgetp/conversations/forgotten').get_data(as_text=True)
    state = env.client.get(f'/api/project/forgetp/conversation/{TARGET}/memory-state').get_data(as_text=True)
    assert 'osprey' not in listing
    assert 'osprey' not in state


def test_the_forget_record_gets_are_human_only(env):
    res = _forget(env)
    for url in ('/api/project/forgetp/conversations/forgotten',
                f'/api/project/forgetp/conversation/{TARGET}/memory-state'):
        refused = env.client.get(url, headers=AGENT)
        assert refused.status_code == 403 and refused.get_json()['error'] == 'human_only'
        typed = env.client.get(url, headers={'Sec-Fetch-Site': 'none', 'Sec-Fetch-Mode': 'navigate'})
        assert typed.status_code == 403             # a URL an agent drove a browser pane to
        assert env.client.get(url, headers=READER).status_code == 200
    listing = env.client.get('/api/project/forgetp/conversations/forgotten', headers=READER).get_json()
    assert [f['forget_id'] for f in listing] == [res['forget_id']]
    assert listing[0]['label'] == 'Tune the osprey cache'


def test_an_agent_cannot_fetch_an_off_the_record_transcript(env):
    url = f'/api/project/forgetp/transcript/{TARGET}'
    assert env.client.get(url, headers=AGENT).status_code == 200      # on the record: as before
    _forget(env)
    refused = env.client.get(url, headers=AGENT)
    assert refused.status_code == 403 and refused.get_json()['error'] == 'off_record'
    assert 'osprey' not in refused.get_data(as_text=True)
    shown = env.client.get(url, headers=READER)
    assert shown.status_code == 200 and 'osprey' in shown.get_data(as_text=True)
    assert env.client.get(f'/api/project/forgetp/transcript/{OTHER}', headers=AGENT).status_code == 200
    # Fails closed: registry unreadable, an agent reads no transcript here.
    (env.home / 'incognito_sessions.json').write_text('{not json', encoding='utf-8')
    assert env.client.get(f'/api/project/forgetp/transcript/{OTHER}', headers=AGENT).status_code == 403


# ── item 5: no agent-log row ────────────────────────────────────────────────

def test_r4_reapply_without_rows_still_removes_the_recorded_lines(env):
    import mc.memory as m
    files_before = {p: p.read_bytes() for p in env.files}
    _forget(env)
    for path, data in files_before.items():
        path.write_bytes(data)
    _drop_rows(env)
    off_record_repair.after_restore('probe')
    log = m._get_session_log_path(env.project).read_text(encoding='utf-8')
    assert 'osprey cache tuned' not in log


def test_reapply_without_rows_works_from_the_tombstone_alone(env):
    """Lines, the note, the search rows and the marks, with the conversation's
    rows gone from the log AND the registry lost: only the forget record
    still names its ids. Counts are what was really done."""
    import mc.memory as m
    files_before = {p: p.read_bytes() for p in env.files}
    first = _forget(env)
    after_forget = {p: p.read_bytes() for p in env.files if p.exists()}
    for path, data in files_before.items():
        path.write_bytes(data)
    _drop_rows(env)
    _lose_registry(env)
    incognito_registry._last_good.clear()           # the restore was on a stopped server
    for p in env.tdir.glob('*.jsonl'):              # ... and brought the transcripts with it
        os.utime(p, (time.time() + 5, time.time() + 5))
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    assert env.fts.cold_search(env.project, 'osprey') != []

    out = off_record_repair.after_restore('test restore')

    assert out['tombstones'] == {'tombstones': 1, 'changed': 1, 'failed': []}
    assert agent_runtime.is_transcript_incognito(TARGET)
    assert agent_runtime.is_transcript_incognito('mcsess-target')
    assert {p: p.read_bytes() for p in env.files if p.exists()} == after_forget
    assert env.fts.cold_search(env.project, 'osprey') == []
    manifest = conversation_forget._load_manifest('forgetp', first['forget_id'])[1]
    again = manifest['reapplied'][-1]
    assert again['log_lines'] == first['log_lines_removed'] == 4
    assert again['notes'] == 1 and again['pointers'] == first['pointers_removed'] == 1
    # The same lines, removed twice, are still four lines in the record.
    now = conversation_forget.summary(manifest)
    assert (now['log_lines_removed'], now['pointers_removed']) == (4, 1)
    assert again['fts_rows_removed'] > 0
    # The line the forget flagged and left (another chat could have written
    # it) is left again, and a same-title line written after the forget by
    # another conversation is not taken.
    log = m._get_session_log_path(env.project)
    assert 'a line two chats could have written' in log.read_text(encoding='utf-8')
    later = f"- [{_ago(-2)[:10]}] **Tune the osprey cache** — a later chat, same title\n"
    log.write_text(log.read_text(encoding='utf-8') + later, encoding='utf-8')
    assert off_record_repair.after_restore('again')['tombstones']['changed'] == 0
    assert later in log.read_text(encoding='utf-8')


def test_r8_forget_without_rows_lists_the_lines_its_transcript_titles(env):
    """ADAPTED: in the probe's fixture the row's task ('Tune the osprey
    cache') is not the transcript's first turn ('tune the osprey cache
    please') and the watermark names no transcript, which no real session
    produces: a session's task IS its first turn, and a watermark records
    its transcript path.

    ADAPTED AGAIN after the third review (Dave: delete only by exact
    identity). With no row, a title is all that links a session-log line to
    this chat, and a title removes nothing: the lines are listed for a
    person (tests/test_off_record_third_review.py confirms them one by
    one). What an id names still goes: the watermark, the note, the search
    rows."""
    import mc.memory as m
    _transcript(env.tdir, TARGET, [
        ('user', '[Now 2026-12-01 09:00 PST] Tune the osprey cache'),
        ('assistant', 'the osprey cache now answers in 40ms')])
    log_path = m._get_session_log_path(env.project)
    log_path.write_text(log_path.read_text(encoding='utf-8').replace(
        '{"session_id":"mcsess-target","running_summary":"osprey"}',
        json.dumps({'session_id': 'mcsess-target', 'running_summary': 'osprey',
                    'transcript_path': str(env.tdir / f'{TARGET}.jsonl')})), encoding='utf-8')
    env.fts.build_index(env.project, data_dir=env.srv.DATA_DIR)
    _drop_rows(env)

    out = _forget(env)

    assert out['log_match'] == 'unmatched'
    manifest = conversation_forget._load_manifest('forgetp', out['forget_id'])[1]
    assert sorted(manifest['ids']) == sorted([TARGET, 'mcsess-target'])   # the watermark linked them
    assert manifest['titled_by'] == 'transcript'
    log = log_path.read_text(encoding='utf-8')
    assert 'osprey cache tuned' in log and 'second osprey entry' in log
    assert 'clayrune:wm:mcsess-target' not in log
    assert 'wren work finished' in log and 'heron migration planned' in log
    archive = m._get_archive_path(env.project).read_text(encoding='utf-8')
    assert 'an older osprey line already archived' in archive
    assert sorted(c['line'].split(' — ')[1] for c in out['log_candidates']) == [
        'an older osprey line already archived', 'osprey cache tuned to 40ms',
        'second osprey entry']
    assert out['notes_moved'] == ['discovery_osprey_cache.md']
    assert out['fts_rows_removed'] > 0 and env.fts.cold_search(env.project, 'osprey') == []
    assert out['log_lines_removed'] == 1            # the watermark, by the id in it


def test_r8_as_written_the_result_says_the_lines_could_not_be_matched(env):
    """The probe's own fixture: no row, and a transcript whose first turn is
    not the title on the lines. Forget cannot attribute them, removes none,
    and says so; what goes by id (marks, search rows) is still done."""
    import mc.memory as m
    _drop_rows(env)
    r = env.client.post(f'/api/project/forgetp/conversation/{TARGET}/forget',
                        json={'confirm': True}, headers=UI)
    out = r.get_json()
    assert r.status_code == 200
    assert out['log_match'] == 'unmatched' and out['log_lines_removed'] == 0
    assert out['fts_rows_removed'] > 0 and env.fts.cold_search(env.project, 'osprey') == []
    assert agent_runtime.is_transcript_incognito(TARGET)
    # The note names a session this forget could not tie to the transcript:
    # reported, not moved.
    assert out['notes_moved'] == []
    assert [n['file'] for n in out['mixed_notes']] == ['discovery_osprey_cache.md', 'shared_note.md']
    assert 'osprey cache tuned' in m._get_session_log_path(env.project).read_text(encoding='utf-8')
    # With its rows a forget says 'rows'.
    assert _forget_other(env)['log_match'] == 'rows'


def _forget_other(env):
    return conversation_forget.forget(env.project, OTHER,
                                      rows=env.srv._load_agent_log('forgetp'),
                                      live_sessions=[], update_agent_log=env.srv._bp_agent._update_agent_log)
