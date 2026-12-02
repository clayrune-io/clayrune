"""Regression tests for the fourth review of off-the-record chats + Forget, at
cc65412b (2026-12-01). Earlier reviews: test_off_record_review.py,
test_conversation_forget_review.py, test_off_record_rereview.py,
test_off_record_third_review.py.

The review blocked on one path. A Forget of a chat that still has its
agent-log row removes the lines that row titles, and the check for another
chat of the same title read the agent log only. A same-titled chat with no
row (in its first turn, or aged out of the capped log) lost its line, and the
fingerprint then kept that line out at every start. The rule since (Dave):

    A title removes a line only when it is SHOWN that no other conversation
    of that title touches those days. A rival found, or a source that could
    not be listed, makes the line a candidate a person confirms.
    Never remove on doubt.

`test_v*` / `test_x4*` follow the reviewer's probe ids (V2, V2b, V3 and X4
failed at cc65412b). A probe is verbatim unless its docstring says how it was
adapted and why.
"""
import os
import time

from mc import conversation_forget, conversation_forget_rivals, off_record_repair
from tests.test_conversation_forget import (  # noqa: F401  (env is a fixture)
    TARGET, UI, env, _forget, _transcript, _undo)
from tests.test_off_record_third_review import (
    ARCHIVED, SECOND, SHARED, TUNED, WM, _append, _drop_rows, _manifest, _paths,
    _seed_signal, _sid_only_signal, _ago)

RIVAL = "- [2026-12-01] **Tune the osprey cache** — the rival chat, on the record, no row left\n"
YESTERDAY = "- [2026-11-30] **Tune the osprey cache** — yesterday's run, another conversation\n"
LIVE_RIVAL = "- [2026-12-01] **Tune the osprey cache** _(live)_ — the rival chat, still running\n"


def _forget_with(env, live):
    return conversation_forget.forget(env.project, TARGET, rows=env.srv._load_agent_log('forgetp'),
                                      live_sessions=live,
                                      update_agent_log=env.srv._bp_agent._update_agent_log)


def _why(out):
    return {c['line'] + '\n': c['why'] for c in out['log_candidates']}


def _removed(out):
    return [i['line'] for f in _manifest(out['forget_id'])[1]['files'] for i in f['removed']
            if i['kind'] == 'line']


# ── V3: a rival that is running and has no row yet ──────────────────────────

def test_v3_same_title_live_rival_without_a_row_is_left(env):
    """VERBATIM scenario. The rival is in its first turn: no agent-log row,
    one `_(live)_` checkpoint line. The route passes it as a live session."""
    log_path, _, _ = _paths(env)
    _append(log_path, LIVE_RIVAL)
    live = [{'project_id': 'forgetp', 'session_id': 'mcsess-rival', 'status': 'running',
             'claude_session_id': 'csid-rival-1', 'task': 'Tune the osprey cache',
             'started_at': '2026-12-01T15:00:00Z'}]
    out = _forget_with(env, live)
    text = log_path.read_text(encoding='utf-8')
    assert LIVE_RIVAL in text
    assert any('still running' in f['line'] for f in out['flagged_log_lines'])
    # Its own two lines carry the same title on the same day: nothing tells
    # them from the rival's, so they are the person's to confirm as well.
    assert TUNED in text and SECOND in text and out['log_lines_removed'] == 1    # the watermark
    assert _why(out) == {TUNED: 'rival', SECOND: 'rival', LIVE_RIVAL: 'rival',
                         ARCHIVED: 'rival', SHARED: 'rival'}
    # A restart takes none of them.
    off_record_repair.after_restore('startup')
    assert log_path.read_text(encoding='utf-8') == text


def test_a_live_rival_on_another_engine_is_a_rival(env):
    """The live source does not look at the engine: a running Codex, Gemini
    or Qwen chat of that title (no Claude id, no transcript here, no row) is
    a rival like any other."""
    for provider in ('codex', 'gemini', 'qwen'):
        live = [{'project_id': 'forgetp', 'session_id': f'mcsess-{provider}', 'status': 'running',
                 'provider': provider, 'provider_session_id': f'{provider}-native-1',
                 'task': 'Tune the osprey cache', 'started_at': '2026-12-01T15:00:00Z'}]
        found = conversation_forget_rivals.live_windows(
            live, {TARGET, 'mcsess-target'}, lambda task: task, '2026-12-01')
        assert found == {'Tune the osprey cache': ('2026-11-30', '2026-12-02')}, provider
    log_path, _, _ = _paths(env)
    _append(log_path, LIVE_RIVAL)
    out = _forget_with(env, live)
    text = log_path.read_text(encoding='utf-8')
    assert LIVE_RIVAL in text and TUNED in text and SECOND in text
    assert _why(out)[LIVE_RIVAL] == 'rival' and _why(out)[TUNED] == 'rival'


def test_the_conversations_own_live_session_is_no_rival(env):
    """Forgetting a chat while it runs: its own session is in the live list
    and must not stand in the way of its own lines."""
    log_path, _, _ = _paths(env)
    own = {'project_id': 'forgetp', 'session_id': 'mcsess-target', 'status': 'running',
           'claude_session_id': TARGET, 'task': 'Tune the osprey cache',
           'started_at': '2026-12-01T11:00:00Z'}
    out = _forget_with(env, [own])
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and SECOND not in text
    assert _why(out) == {SHARED: 'rival'}


# ── V2: a rival of the same day with no row ─────────────────────────────────

def test_v2_same_title_same_day_rival_with_a_transcript_and_no_row_is_left(env):
    """ADAPTED: the probe's rival is a bare line (no row, no transcript, not
    running) inside the days the agent log still covers. Here it has what a
    real conversation leaves when its row is gone: its transcript."""
    log_path, _, _ = _paths(env)
    _append(log_path, RIVAL)
    _transcript(env.tdir, 'csid-rival-1', [('user', 'Tune the osprey cache'), ('assistant', 'ok')])
    out = _forget(env)
    text = log_path.read_text(encoding='utf-8')
    assert RIVAL in text and TUNED in text and SECOND in text
    assert _why(out)[RIVAL] == 'rival' and _why(out)[TUNED] == 'rival'
    assert any('no row left' in f['line'] for f in out['flagged_log_lines'])
    assert _removed(out) == []


def test_a_rival_transcript_in_an_agent_worktree_dir_is_found(env):
    """An isolated agent's transcript sits in `<project>--clayrune-agents-<sid>`,
    and outlives the worktree."""
    log_path, _, _ = _paths(env)
    _append(log_path, RIVAL)
    wt = env.tdir.with_name(env.tdir.name + '--clayrune-agents-0123456789ab')
    wt.mkdir()
    _transcript(wt, 'csid-rival-wt', [('user', 'Tune the osprey cache'), ('assistant', 'ok')])
    out = _forget(env)
    assert RIVAL in log_path.read_text(encoding='utf-8') and _why(out)[RIVAL] == 'rival'


def test_a_same_titled_transcript_last_written_before_those_days_is_no_rival(env):
    """Two months ago is another conversation's time, not these days'."""
    log_path, _, _ = _paths(env)
    path = env.tdir / 'csid-long-ago.jsonl'
    _transcript(env.tdir, 'csid-long-ago', [('user', 'Tune the osprey cache'), ('assistant', 'ok')])
    old = time.time() - 60 * 86400
    os.utime(path, (old, old))
    out = _forget(env)
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and SECOND not in text
    assert sorted(_removed(out)) == sorted([TUNED, SECOND, ARCHIVED])


# ── V2b: a rival whose row has aged out of the capped log ───────────────────

def _age_out_before_december(env):
    """The capped agent log now starts on 2026-12-01: every older row is gone."""
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: log.__setitem__(
        slice(None), [r for r in log if str(r.get('ts', '')) >= '2026-12-01']))


def test_v2b_where_the_log_no_longer_reaches_nothing_goes_by_title(env):
    """ADAPTED: in the probe's fixture the log still holds a row of
    2026-11-20, so it reaches the rival's day and shows no row for it. Here
    the rows before 2026-12-01 have aged out, which is the case the probe
    names: a rival of 11-30 (or of the log's first day) may have no row."""
    log_path, arc_path, _ = _paths(env)
    _append(log_path, YESTERDAY)
    _append(log_path, RIVAL)
    _age_out_before_december(env)
    assert conversation_forget_rivals.log_reach(env.srv._load_agent_log('forgetp')) == '2026-12-02'
    out = _forget(env)
    text = log_path.read_text(encoding='utf-8')
    assert YESTERDAY in text and RIVAL in text and TUNED in text and SECOND in text
    assert ARCHIVED in arc_path.read_text(encoding='utf-8')
    assert _removed(out) == [] and out['log_match'] == 'rows'
    why = _why(out)
    assert why[YESTERDAY] == why[RIVAL] == why[TUNED] == why[SECOND] == 'unproven'
    assert why[SHARED] == 'rival'                 # another chat's row still names it
    off_record_repair.after_restore('startup')
    assert log_path.read_text(encoding='utf-8') == text


def test_c2_reach_is_not_set_by_the_forgotten_chats_own_start(env):
    """Fifth review, probe C2, VERBATIM scenario. The forgotten chat's row
    began on 10-01 and was last written on 12-01; every other row is of
    11-20 or later. A same-titled line of 10-20 has no row, no transcript
    and no live session: the log does not reach that day, whatever the
    forgotten chat's own first day is."""
    log_path, _, _ = _paths(env)
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: [
        r.__setitem__('started_at', '2026-10-01T11:00:00Z')
        for r in log if r.get('session_id') == 'mcsess-target'])
    october = "- [2026-10-20] **Tune the osprey cache** — a chat of October, its row long gone\n"
    _append(log_path, october)
    out = _forget(env)
    assert october in log_path.read_text(encoding='utf-8')
    assert _why(out)[october] == 'unproven' and october not in _removed(out)
    off_record_repair.after_restore('startup')
    assert october in log_path.read_text(encoding='utf-8')


def test_log_reach_follows_the_last_write_not_the_session_start():
    reach = conversation_forget_rivals.log_reach
    rows = [{'started_at': '2026-10-01T11:00:00Z', 'ts': '2026-12-01T12:00:00Z'},
            {'started_at': '2026-11-20T09:00:00Z', 'ts': '2026-11-20T10:00:00Z'}]
    assert reach(rows) == '2026-11-21'
    assert reach([{'started_at': '2026-11-25T09:00:00Z'}]) == '2026-11-26'    # no ts: its start
    assert reach([]) == '' and reach([{'task': 'undated'}]) == ''


# ── a source that could not be listed clears nothing ────────────────────────

def test_live_sessions_not_listed_removes_nothing_by_title(env):
    log_path, _, _ = _paths(env)
    out = conversation_forget.forget(env.project, TARGET, rows=env.srv._load_agent_log('forgetp'),
                                     update_agent_log=env.srv._bp_agent._update_agent_log)
    assert TUNED in log_path.read_text(encoding='utf-8') and _removed(out) == []
    assert out['rivals_unlisted'] == ['live sessions']
    assert _why(out)[TUNED] == 'unproven'
    assert WM not in log_path.read_text(encoding='utf-8')      # an id still removes


def test_transcripts_not_listable_removes_nothing_by_title(env, monkeypatch):
    log_path, _, _ = _paths(env)

    def boom(*a, **k):
        raise OSError('transcript dir unreadable')
    monkeypatch.setattr(conversation_forget_rivals, 'transcript_windows', boom)
    out = _forget(env)
    assert TUNED in log_path.read_text(encoding='utf-8') and _removed(out) == []
    assert out['rivals_unlisted'] == ['transcripts']
    assert _why(out)[TUNED] == 'unproven'


def test_plan_log_removal_without_rival_discovery_removes_no_titled_line(env):
    import mc.memory as m
    rows = env.srv._load_agent_log('forgetp')
    own, other = conversation_forget._own_rows([TARGET, 'mcsess-target'], rows)
    log_path, _, _ = _paths(env)
    text = log_path.read_text(encoding='utf-8')
    kept, removed, _, candidates = conversation_forget.plan_log_removal(
        text, [TARGET, 'mcsess-target'], own, other, group_key=m._entry_group_key,
        entry_label=m._entry_label, wm_prefix=m._MEM_WM_PREFIX, file=log_path.name)
    assert [r['kind'] for r in removed] == ['watermark']
    assert TUNED in kept and {c['why'] for c in candidates} == {'unproven', 'rival'}


# ── every removal stays fingerprinted ───────────────────────────────────────

def test_a_confirmed_rival_candidate_is_fingerprinted_and_stays_out(env):
    """The person says the flagged line IS this chat's: it goes, by its
    fingerprint, and a restore cannot bring it back. Undo can."""
    log_path, _, _ = _paths(env)
    _append(log_path, RIVAL)
    _transcript(env.tdir, 'csid-rival-1', [('user', 'Tune the osprey cache'), ('assistant', 'ok')])
    restored = log_path.read_bytes()
    out = _forget(env)
    pick = next(c for c in out['log_candidates'] if c['line'] + '\n' == TUNED)
    url = f"/api/project/forgetp/conversations/forgotten/{out['forget_id']}/confirm-line"
    r = env.client.post(url, json={'file': pick['file'], 'sha256': pick['sha256']}, headers=UI)
    assert r.status_code == 200, r.get_data(as_text=True)
    items = [i for f in _manifest(out['forget_id'])[1]['files'] for i in f['removed']]
    assert all(i.get('sha256') and i.get('kind') for i in items)
    assert [i['line'] for i in items if i['kind'] == 'line'] == [TUNED]
    log_path.write_bytes(restored)                              # a backup comes back
    off_record_repair.after_restore('startup')
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and RIVAL in text and SECOND in text
    _undo(env, out['forget_id'])
    assert TUNED in log_path.read_text(encoding='utf-8')


def test_a_candidate_moved_to_the_archive_since_can_still_be_confirmed(env):
    """Fourth review, minor: the line was listed in the session log and
    demoted to the archive before the person confirmed it. The confirm looks
    in all three files by fingerprint, as the re-apply does."""
    log_path, arc_path, _ = _paths(env)
    _append(log_path, RIVAL)
    _transcript(env.tdir, 'csid-rival-1', [('user', 'Tune the osprey cache'), ('assistant', 'ok')])
    out = _forget(env)
    pick = next(c for c in out['log_candidates'] if c['line'] + '\n' == TUNED)
    assert pick['file'] == log_path.name
    log_path.write_bytes(log_path.read_text(encoding='utf-8').replace(TUNED, '').encode('utf-8'))
    _append(arc_path, TUNED)                                    # demoted since
    url = f"/api/project/forgetp/conversations/forgotten/{out['forget_id']}/confirm-line"
    r = env.client.post(url, json={'file': pick['file'], 'sha256': pick['sha256']}, headers=UI)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert TUNED not in arc_path.read_text(encoding='utf-8')
    assert TUNED not in [c['line'] + '\n' for c in r.get_json()['log_candidates']]
    removed = {f['file']: [i['line'] for i in f['removed'] if i['kind'] == 'line']
               for f in _manifest(out['forget_id'])[1]['files']}
    assert TUNED in removed[arc_path.name]
    assert all(i.get('sha256') for f in _manifest(out['forget_id'])[1]['files'] for i in f['removed'])
    _undo(env, out['forget_id'])
    assert TUNED in arc_path.read_text(encoding='utf-8')


# ── X4: the unchecked-signals count ─────────────────────────────────────────

def test_x4_unlinked_signal_is_reported_when_an_earlier_link_has_no_transcript(env):
    """VERBATIM scenario. The chat continues another session (a rollover whose
    earlier transcript is gone, or a handoff from another engine). The forget
    learns that id from the handoff header; no file is behind it, and it is
    no Clayrune session id."""
    ts = _ago(9)
    _seed_signal(_sid_only_signal(ts), ts)
    log_path, _, _ = _paths(env)
    log_path.write_bytes(log_path.read_text(encoding='utf-8').replace(WM, '').encode('utf-8'))
    first = ('=== Prior conversation, started on claude (session csid-gone-0), handed off here ===\n'
             'user: tune it\n'
             '=== End of prior conversation. Continue from here, using the above as real context. ===\n'
             'Tune the osprey cache')
    _transcript(env.tdir, TARGET, [('user', first), ('assistant', 'done')])
    _drop_rows(env, 'mcsess-target')
    out = _forget(env)
    assert out['ids_marked'] == 2
    assert out['signals_removed'] == 0 and out['signals_unchecked'] == 1


def test_a_forget_by_session_id_still_reports_no_unchecked_signal(env):
    """The other side of X4: an id with no transcript that the person gave
    (not one read from a handoff header) is the session id, and the signal
    is matched by it."""
    ts = _ago(9)
    _seed_signal(_sid_only_signal(ts), ts)
    _drop_rows(env, 'mcsess-target')
    out = conversation_forget.forget(env.project, 'mcsess-target',
                                     rows=env.srv._load_agent_log('forgetp'), live_sessions=[],
                                     update_agent_log=env.srv._bp_agent._update_agent_log)
    assert out['signals_removed'] == 1 and out['signals_unchecked'] == 0
