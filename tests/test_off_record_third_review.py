"""Regression tests for the third review of off-the-record chats + Forget, at
ebea7f1f (2026-12-01). Earlier reviews: test_off_record_review.py,
test_conversation_forget_review.py, test_off_record_rereview.py.

The review blocked on one class: the re-apply that runs at every server start
matched by title and by note filename, and removed memory that belonged to
conversations nobody had forgotten. The rule since (Dave, 2026-12-01):

    DELETE ONLY BY EXACT IDENTITY, NEVER BY RESEMBLANCE.

`test_t*` names follow the reviewer's probe ids (T3 to T7 failed at ebea7f1f).
A probe is verbatim unless its docstring says how it was adapted and why.
Two things are checked throughout: innocent data survives a restart, and
forgotten data stays gone.
"""
import json
from datetime import datetime, timedelta, timezone

from mc import (conversation_forget, conversation_forget_exact,
                conversation_forget_signals, off_record_repair)
from tests.test_conversation_forget import (  # noqa: F401  (env is a fixture)
    OTHER, TARGET, UI, env, _forget, _note, _transcript, _undo)

WM = ('<!-- clayrune:wm:mcsess-target {"session_id":"mcsess-target",'
      '"running_summary":"osprey"} -->\n')
TUNED = "- [2026-12-01] **Tune the osprey cache** — osprey cache tuned to 40ms\n"
SECOND = "- [2026-12-01] **Tune the osprey cache** _(live)_ — second osprey entry\n"
ARCHIVED = "- [2026-12-01] **Tune the osprey cache** — an older osprey line already archived\n"
SHARED = "- [2026-12-01] **Shared standup title** — a line two chats could have written\n"
POINTER = "- [Osprey cache](discovery_osprey_cache.md) — tuned to 40ms\n"


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def _drop_rows(env, session_id='mcsess-target'):
    """The conversation's rows age out of the capped agent log."""
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: log.__setitem__(
        slice(None), [r for r in log if r.get('session_id') != session_id]))


def _paths(env):
    import mc.memory as m
    return (m._get_session_log_path(env.project), m._get_archive_path(env.project),
            m._get_memory_path(env.project))


def _append(path, line):
    path.write_bytes((path.read_text(encoding='utf-8') + line).encode('utf-8'))


def _manifest(forget_id):
    return conversation_forget._load_manifest('forgetp', forget_id)


def _sid_only_signal(ts):
    return {'sid': 'mcsess-target', 'ts': ts, 'scope_tag': 'project', 'unattended': False,
            'kind': 'preference', 'phrase': 'osprey cache preference',
            'exact': 'fp-exact-osprey', 'coarse': 'fp-coarse-osprey',
            'summary': 'wants the osprey cache held at 40ms',
            'evidence_quote': 'keep the osprey cache at 40ms and tell nobody'}


def _seed_signal(sig, proposed_at):
    import mc.distiller as d
    with d._get_skill_stats_lock('forgetp'):
        stats = d._read_skill_stats_for_update('forgetp')
        stats['signals'].append(sig)
        stats['outbox'][f"{sig['exact']}:{sig['kind']}"] = {'last_proposed_at': proposed_at}
        d._write_skill_stats('forgetp', stats)


def _signals():
    import mc.distiller as d
    return json.loads(d._skill_stats_path('forgetp').read_text(encoding='utf-8'))['signals']


# ── N1: a restart removed memory of conversations nobody forgot ─────────────

def test_t3_flagged_line_survives_demotion_and_row_aging(env):
    """A line Forget FLAGGED and left (it equally matches another chat) is
    later demoted to the archive file; the other chat's row ages out of the
    capped agent log; the server restarts."""
    log_path, arc_path, _ = _paths(env)
    out = _forget(env)
    assert any('Shared standup title' in f['line'] for f in out['flagged_log_lines'])
    text = log_path.read_text(encoding='utf-8')
    assert SHARED in text
    log_path.write_bytes(text.replace(SHARED, '').encode('utf-8'))
    _append(arc_path, SHARED)
    _drop_rows(env, 'mcsess-other')
    off_record_repair.after_restore('startup')
    assert SHARED in arc_path.read_text(encoding='utf-8')


def test_t4_same_title_redo_after_forget_keeps_its_line(env):
    """The user forgets a chat and re-runs the same prompt the same day in a
    new, on-record chat. Its row later ages out. The server restarts."""
    log_path, _, _ = _paths(env)
    _forget(env)
    day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    redo = f"- [{day}] **Tune the osprey cache** — the redo chat, on the record, another conversation\n"
    _append(log_path, redo)
    off_record_repair.after_restore('startup')      # no row for the redo: aged out
    assert redo in log_path.read_text(encoding='utf-8')
    # ... and on a redo dated on the forgotten chat's own day, row or no row.
    same_day = "- [2026-12-01] **Tune the osprey cache** — a redo dated the day of the forgotten chat\n"
    _append(log_path, same_day)
    out = off_record_repair.after_restore('startup')
    assert out['tombstones']['changed'] == 0
    assert same_day in log_path.read_text(encoding='utf-8')


def test_t4b_same_title_redo_with_its_row_present(env):
    log_path, _, _ = _paths(env)
    _forget(env)
    now = datetime.now(timezone.utc)
    redo = f"- [{now.strftime('%Y-%m-%d')}] **Tune the osprey cache** — the redo chat, on the record\n"
    _append(log_path, redo)
    stamp = now.strftime('%Y-%m-%dT%H:%M:%SZ')
    env.srv._bp_agent._update_agent_log('forgetp', lambda log: log.append(
        {'ts': stamp, 'started_at': stamp, 'task': 'Tune the osprey cache', 'summary': 'redo',
         'status': 'completed', 'session_id': 'mcsess-redo', 'claude_session_id': 'csid-redo-1',
         'claude_session_ids': ['csid-redo-1'], 'provider': 'claude', 'scribed': True}))
    off_record_repair.after_restore('startup')
    assert redo in log_path.read_text(encoding='utf-8')


def test_t5_new_note_with_a_moved_notes_name_keeps_its_index_pointer(env):
    """A later on-record session writes a NEW note under the filename the
    forget moved out, and indexes it. The server restarts."""
    _, _, mem_path = _paths(env)
    _forget(env)
    note = env.mem_dir / 'discovery_osprey_cache.md'
    assert not note.exists()
    note.write_bytes(_note(OTHER, by='scribe:mcsess-other').encode('utf-8'))
    pointer = "- [Osprey cache](discovery_osprey_cache.md) — written later by another chat\n"
    _append(mem_path, pointer)
    off_record_repair.after_restore('startup')
    assert note.exists()
    assert pointer in mem_path.read_text(encoding='utf-8')


def test_a_recorded_pointer_is_not_replayed_while_a_note_has_its_name(env):
    """T5, harder: the new chat's index line is byte-for-byte the one the
    forget removed. Its fingerprint matches; its note exists, so it stays.
    Once that note is gone the same line is a dangling pointer and goes."""
    _, _, mem_path = _paths(env)
    _forget(env)
    assert POINTER not in mem_path.read_text(encoding='utf-8')
    note = env.mem_dir / 'discovery_osprey_cache.md'
    note.write_bytes(_note(OTHER, by='scribe:mcsess-other').encode('utf-8'))
    _append(mem_path, POINTER)
    off_record_repair.after_restore('startup')
    assert note.exists() and POINTER in mem_path.read_text(encoding='utf-8')
    note.unlink()
    off_record_repair.after_restore('startup')
    assert POINTER not in mem_path.read_text(encoding='utf-8')


def test_forgotten_lines_stay_gone_wherever_a_restore_puts_them(env):
    """The other half: what the forget removed is removed again by its
    fingerprint, in whichever of the three memory files it reappears (a
    session-log line is demoted to the archive as it ages)."""
    log_path, arc_path, mem_path = _paths(env)
    before = {p: p.read_bytes() for p in env.files}
    _forget(env)
    for path, data in before.items():
        path.write_bytes(data)                      # an offline restore
    text = log_path.read_text(encoding='utf-8')
    log_path.write_bytes(text.replace(TUNED, '').encode('utf-8'))
    _append(arc_path, TUNED)                        # ... and one line already demoted
    out = off_record_repair.after_restore('startup')
    assert out['tombstones'] == {'tombstones': 1, 'changed': 1, 'failed': []}
    log, archive = log_path.read_text(encoding='utf-8'), arc_path.read_text(encoding='utf-8')
    for gone in (TUNED, SECOND, ARCHIVED, WM):
        assert gone not in log and gone not in archive
    assert POINTER not in mem_path.read_text(encoding='utf-8')
    assert not (env.mem_dir / 'discovery_osprey_cache.md').exists()
    # What was never the forgotten chat's is all still there.
    assert SHARED in log and 'wren work finished' in log and 'heron migration planned' in log
    assert 'two months earlier, not this chat' in archive
    assert 'Heron plan' in mem_path.read_text(encoding='utf-8')
    assert off_record_repair.after_restore('startup')['tombstones']['changed'] == 0


def test_every_removed_line_pointer_and_note_is_recorded_with_its_fingerprint(env):
    out = _forget(env)
    _, manifest = _manifest(out['forget_id'])
    kinds = {}
    for entry in manifest['files']:
        for item in entry['removed']:
            assert item['sha256'] == conversation_forget_exact.line_hash(item['line'])
            kinds.setdefault(entry['file'], []).append(item['kind'])
    log_path, arc_path, mem_path = _paths(env)
    assert sorted(kinds[log_path.name]) == ['line', 'line', 'watermark']
    assert kinds[arc_path.name] == ['line']
    assert kinds[mem_path.name] == ['pointer']
    pointer = manifest['files'][-1]['removed'][0]
    assert pointer['target'] == 'discovery_osprey_cache.md'
    assert [(n['file'], len(n['sha256'])) for n in manifest['notes']] == [
        ('discovery_osprey_cache.md', 64)]
    assert 'windows' not in manifest                # no title is kept to match by


def test_t9_undo_after_boot_reapplies_restores_memory(env):
    before = {p.name: p.read_bytes() for p in env.files if p.exists()}
    out = _forget(env)
    off_record_repair.after_restore('startup')
    off_record_repair.after_restore('startup')
    _undo(env, out['forget_id'])
    assert {p.name: p.read_bytes() for p in env.files if p.exists()} == before


# ── a record written before fingerprints ────────────────────────────────────

def test_a_record_without_fingerprints_is_reapplied_by_id_only_and_says_so(env, monkeypatch):
    """A forget record written at ebea7f1f holds raw removed lines and title
    windows. Its removed list may hold lines an earlier title match took from
    another chat, so none of it is replayed: ids only, logged once."""
    log_path, arc_path, mem_path = _paths(env)
    before = {p: p.read_bytes() for p in env.files}
    out = _forget(env)
    dest, manifest = _manifest(out['forget_id'])
    for entry in manifest['files']:
        entry['removed'] = [{'line': i['line'], 'prev': i['prev']} for i in entry['removed']]
    manifest['windows'] = {'Tune the osprey cache': ['2026-11-30', '2026-12-02']}
    manifest.pop('candidates')
    conversation_forget._save(dest, manifest)
    for path, data in before.items():
        path.write_bytes(data)
    logged = []
    monkeypatch.setattr(conversation_forget, '_log', lambda msg, **_: logged.append(msg))

    first = off_record_repair.after_restore('startup')

    assert first['tombstones']['changed'] == 1
    log = log_path.read_text(encoding='utf-8')
    # By id: the watermark, the note (its provenance names the ids) and the
    # pointer of that note; the marks and the search rows.
    assert WM not in log and not (env.mem_dir / 'discovery_osprey_cache.md').exists()
    assert POINTER not in mem_path.read_text(encoding='utf-8')
    assert env.fts.cold_search(env.project, 'osprey') == []
    # By title: nothing. The recorded lines came back with the restore and stay.
    assert TUNED in log and SECOND in log
    assert ARCHIVED in arc_path.read_text(encoding='utf-8')
    said = [m for m in logged if 'written before fingerprints' in m]
    assert len(said) == 1 and '3 recorded line(s)' in said[0] and '1 title window(s)' in said[0]

    again = off_record_repair.after_restore('startup')
    assert again['tombstones']['changed'] == 0
    assert len([m for m in logged if 'written before fingerprints' in m]) == 1


# ── N3: a forget with no agent-log row ──────────────────────────────────────

def test_t7_rowless_forget_leaves_or_flags_the_neighbouring_run(env):
    """Rows aged out; a neighbouring on-record chat with the same title one
    day earlier (a daily scheduled task). Row-less forget of ONE run."""
    log_path, _, _ = _paths(env)
    _transcript(env.tdir, TARGET, [('user', 'Tune the osprey cache'), ('assistant', 'done')])
    neighbour = "- [2026-11-30] **Tune the osprey cache** — the run of the day before, another conversation\n"
    _append(log_path, neighbour)
    _drop_rows(env, 'mcsess-target')
    out = _forget(env)
    text = log_path.read_text(encoding='utf-8')
    flagged = json.dumps(out.get('flagged_log_lines'))
    assert neighbour in text or 'day before' in flagged
    # Nothing a title matched was removed: this run's lines are still there
    # too, and all of them are listed for a person.
    assert TUNED in text and SECOND in text
    assert out['log_match'] == 'unmatched'
    listed = [c['line'] + '\n' for c in out['log_candidates']]
    assert sorted(listed) == sorted([TUNED, SECOND, ARCHIVED, neighbour])
    # A restart takes none of them either.
    off_record_repair.after_restore('startup')
    assert log_path.read_text(encoding='utf-8') == text


def test_a_person_confirms_each_candidate_and_only_that_removes_it(env):
    log_path, arc_path, _ = _paths(env)
    _transcript(env.tdir, TARGET, [('user', 'Tune the osprey cache'), ('assistant', 'done')])
    neighbour = "- [2026-11-30] **Tune the osprey cache** — the run of the day before, another conversation\n"
    _append(log_path, neighbour)
    _drop_rows(env, 'mcsess-target')
    before = {p.name: p.read_bytes() for p in env.files if p.exists()}
    out = _forget(env)
    assert out['log_lines_removed'] == 0
    by_line = {c['line'] + '\n': c for c in out['log_candidates']}
    url = f"/api/project/forgetp/conversations/forgotten/{out['forget_id']}/confirm-line"
    pick = {'file': by_line[TUNED]['file'], 'sha256': by_line[TUNED]['sha256']}

    # An agent's curl is refused, and so is a line the forget did not list.
    assert env.client.post(url, json=pick).status_code == 403
    assert TUNED in log_path.read_text(encoding='utf-8')
    wren = conversation_forget_exact.line_hash("- [2026-12-01] **Unrelated wren work** — wren work finished")
    r = env.client.post(url, json={'file': log_path.name, 'sha256': wren}, headers=UI)
    assert r.status_code == 409 and 'wren work finished' in log_path.read_text(encoding='utf-8')

    r = env.client.post(url, json=pick, headers=UI)
    res = r.get_json()
    assert r.status_code == 200 and res['log_lines_removed'] == 1
    assert sorted(c['line'] + '\n' for c in res['log_candidates']) == sorted(
        [SECOND, ARCHIVED, neighbour])
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and SECOND in text and neighbour in text
    assert env.client.post(url, json=pick, headers=UI).status_code == 409      # once

    # A restore brings the confirmed line back: its fingerprint takes it out
    # again. The lines nobody confirmed are left, restart after restart.
    _append(log_path, TUNED)
    out2 = off_record_repair.after_restore('startup')
    assert out2['tombstones']['changed'] == 1
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and SECOND in text and neighbour in text
    assert ARCHIVED in arc_path.read_text(encoding='utf-8')
    assert off_record_repair.after_restore('startup')['tombstones']['changed'] == 0

    _undo(env, out['forget_id'])
    after = {p.name: p.read_bytes() for p in env.files if p.exists()}
    assert sorted(after[log_path.name].decode().splitlines()) == sorted(
        before[log_path.name].decode().splitlines())
    assert {k: v for k, v in after.items() if k != log_path.name} == {
        k: v for k, v in before.items() if k != log_path.name}


def test_with_its_row_a_forget_still_removes_its_own_titled_lines(env):
    """The one place a title selects a removal: a person's Forget of a chat
    whose own agent-log row carries that title on those days, when no other
    conversation of that title touches them (tests/test_off_record_fourth_review.py).
    The standup line is another chat's too: it is left, and listed."""
    log_path, _, _ = _paths(env)
    out = _forget(env)
    assert out['log_match'] == 'rows'
    assert [(c['line'] + '\n', c['why']) for c in out['log_candidates']] == [(SHARED, 'rival')]
    text = log_path.read_text(encoding='utf-8')
    assert TUNED not in text and SECOND not in text and SHARED in text


# ── N2: signals stored with a session id only ───────────────────────────────

def test_t6_rowless_forget_of_a_chat_with_sid_only_signals(env):
    """ADAPTED: one server start happens while the conversation's row is
    still in the log, as on any install that restarts within the log's
    reach. That start copies the row's transcript ids onto the signal, which
    is what lets a forget that knows only the transcript id find it later.
    Everything else is the probe: the signal is stored with `sid` only, the
    finished session left no watermark, the rows age out, then Forget."""
    import mc.distiller as d
    ts = _ago(9)
    _seed_signal(_sid_only_signal(ts), ts)
    assert off_record_repair.after_restore('startup')['signals_stamped'] == 1
    assert _signals()[-1]['csids'] == [TARGET]
    assert off_record_repair.after_restore('startup')['signals_stamped'] == 0     # idempotent
    log_path, _, _ = _paths(env)
    log_path.write_bytes(log_path.read_text(encoding='utf-8').replace(WM, '').encode('utf-8'))
    _drop_rows(env, 'mcsess-target')
    out = _forget(env)
    assert out['signals_removed'] == 1 and out['signals_unchecked'] == 0
    assert 'osprey' not in json.dumps(d._aggregate_per_project('forgetp', env.project, []))
    assert 'tell nobody' not in d._skill_stats_path('forgetp').read_text(encoding='utf-8')
    # Undo gives the signal back once, stamp and all.
    _undo(env, out['forget_id'])
    assert [s['evidence_quote'] for s in _signals()] == ['keep the osprey cache at 40ms and tell nobody']


def test_t6_as_written_the_result_says_which_signals_it_could_not_check(env):
    """The probe's own order: the row is gone before any start could stamp
    the signal, and the session left no watermark. Nothing on disk ties
    `mcsess-target` to the transcript, and a forget does not guess: the
    signal is not removed, and the result counts it as unchecked."""
    ts = _ago(9)
    _seed_signal(_sid_only_signal(ts), ts)
    log_path, _, _ = _paths(env)
    log_path.write_bytes(log_path.read_text(encoding='utf-8').replace(WM, '').encode('utf-8'))
    _drop_rows(env, 'mcsess-target')
    out = _forget(env)
    assert out['signals_removed'] == 0 and out['signals_unchecked'] == 1
    assert conversation_forget_signals.unlinked_count('forgetp') == 1


def test_a_sid_only_signal_is_matched_against_every_id_the_tombstone_holds(env):
    """A signal stored with `sid` only belongs to the conversation when that
    sid is ANY id of the forget record: here the record was made by the
    transcript id and holds the session id from the row. A restore brings
    the signal back after the rows are gone; the tombstone's own ids find it."""
    import mc.distiller as d
    ts = _ago(9)
    sig = _sid_only_signal(ts)
    _seed_signal(sig, ts)
    out = _forget(env)                              # by TARGET, the transcript id
    assert out['signals_removed'] == 1 and _signals() == []
    assert 'mcsess-target' in _manifest(out['forget_id'])[1]['ids']
    _drop_rows(env, 'mcsess-target')
    _seed_signal(dict(sig), ts)                     # the restore
    done = off_record_repair.after_restore('startup')
    assert done['tombstones']['changed'] == 1 and _signals() == []
    assert 'osprey' not in json.dumps(d._aggregate_per_project('forgetp', env.project, []))
    # Another session's sid-only signal is nobody's to take.
    theirs = dict(sig, sid='mcsess-other', exact='fp-heron', coarse='fp-heron-c')
    _seed_signal(theirs, ts)
    off_record_repair.after_restore('startup')
    assert [s['sid'] for s in _signals()] == ['mcsess-other']
    assert _signals()[0]['csids'] == [OTHER]        # stamped from its row, not removed
