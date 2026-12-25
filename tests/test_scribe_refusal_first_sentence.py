"""S2.1: the Scribe refusal markers are tested against the first sentence only.

Before, a marker anywhere in the reply threw the summary away, so a true
summary of a session about a permission problem was lost.
"""
import threading

import pytest

from mc import scribe_refusal as sr

PERMISSION_SUMMARY = (
    "Diagnosed the 403 on the nightly deploy job. The service account was "
    "missing the storage role. Agents don't have access to the billing "
    "project until an owner grants it, so the fix is parked.")
REFUSAL = "I don't see a transcript in your message. Please paste the session."


# ── The helper ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('text, expected', [
    ('One. Two. Three.', 'One.'),
    ('  Leading space. Then more.', 'Leading space.'),
    ('No end mark at all', 'No end mark at all'),
    ('Shipped v2.0 of file.py today. Next.', 'Shipped v2.0 of file.py today.'),
    ('First line\nsecond line.', 'First line'),
    ('Really? Yes.', 'Really?'),
    ('Ends here.', 'Ends here.'),
    ('', ''),
    (None, ''),
    (42, ''),
])
def test_first_sentence(text, expected):
    assert sr.first_sentence(text) == expected


def test_a_marker_in_the_first_sentence_is_a_refusal():
    assert sr.opens_with_refusal(REFUSAL, ("i don't see a transcript",)) is True


def test_a_marker_after_the_first_sentence_is_not():
    assert sr.opens_with_refusal(PERMISSION_SUMMARY, ("don't have access to",)) is False


def test_the_match_ignores_case_of_the_reply():
    assert sr.opens_with_refusal("NO TRANSCRIPT was given.", ("no transcript",)) is True


def test_empty_text_is_not_a_refusal():
    assert sr.opens_with_refusal('', ("no transcript",)) is False
    assert sr.opens_with_refusal(None, ("no transcript",)) is False


# ── The Scribe, single call ──────────────────────────────────────────────────

@pytest.fixture
def mem():
    import server  # noqa: F401: initialize the real module's injected dependencies
    from mc import memory
    return memory


def test_a_true_summary_of_a_permission_problem_is_kept(mem, monkeypatch):
    assert "don't have access to" in mem._SCRIBE_REFUSAL_MARKERS
    monkeypatch.setattr(mem, '_scribe_call', lambda model, instr, body: PERMISSION_SUMMARY)
    out, reason = mem._scribe_summarize_text('ACTION x\nRESULT: y', 'haiku')
    assert reason == 'extracted'
    assert out == PERMISSION_SUMMARY[:300]


def test_a_reply_that_opens_with_a_refusal_is_still_refused(mem, monkeypatch):
    monkeypatch.setattr(mem, '_scribe_call', lambda model, instr, body: REFUSAL)
    out, reason = mem._scribe_summarize_text('ACTION x\nRESULT: y', 'haiku')
    assert (out, reason) == (None, 'model_refused')


@pytest.mark.parametrize('marker_index', range(14))
def test_every_marker_still_refuses_when_it_opens_the_reply(mem, monkeypatch, marker_index):
    marker = mem._SCRIBE_REFUSAL_MARKERS[marker_index]
    monkeypatch.setattr(mem, '_scribe_call',
                        lambda model, instr, body: f'Sorry, {marker} here. Did real work later.')
    assert mem._scribe_summarize_text('ACTION x', 'haiku') == (None, 'model_refused')


def test_the_marker_list_has_the_size_the_test_above_covers(mem):
    assert len(mem._SCRIBE_REFUSAL_MARKERS) == 14


# ── The Scribe, map and reduce ───────────────────────────────────────────────

def _long_text(mem, monkeypatch):
    monkeypatch.setattr(mem, '_SCRIBE_SINGLE_LIMIT', 40)
    return '\n'.join(f'ACTION step {i} of the long session' for i in range(4))


def test_a_chunk_result_that_mentions_access_later_is_kept(mem, monkeypatch):
    text = _long_text(mem, monkeypatch)

    def call(model, instr, body):
        if instr == mem._SCRIBE_MAP_PROMPT:
            return PERMISSION_SUMMARY
        return 'Fixed the deploy job permission problem.'
    monkeypatch.setattr(mem, '_scribe_call', call)
    assert mem._scribe_summarize_text(text, 'haiku') == (
        'Fixed the deploy job permission problem.', 'extracted')


def test_a_chunk_result_that_opens_with_a_refusal_fails_the_summary(mem, monkeypatch):
    text = _long_text(mem, monkeypatch)
    monkeypatch.setattr(mem, '_scribe_call', lambda model, instr, body: (
        REFUSAL if instr == mem._SCRIBE_MAP_PROMPT else 'A summary.'))
    assert mem._scribe_summarize_text(text, 'haiku') == (None, 'model_error')


# ── The checkpoint reduce ────────────────────────────────────────────────────

@pytest.fixture
def checkpoint(mem, tmp_path, monkeypatch):
    project = {'id': 'checkpoint-test', 'name': 'Checkpoint test'}
    monkeypatch.setattr(mem, '_get_memory_path', lambda p: tmp_path / 'MEMORY.md')
    monkeypatch.setattr(mem, 'load_project', lambda pid: project)
    monkeypatch.setattr(mem, '_should_condense', lambda *a, **k: False)
    monkeypatch.setattr(mem, '_dispatch_condense', lambda *a: None)
    monkeypatch.setattr(mem, '_get_checkpoint_sema', lambda pid: threading.Semaphore(1))
    monkeypatch.setattr(mem, '_checkpoint_guard', threading.Lock())
    monkeypatch.setattr(mem, '_checkpoint_inflight', set())
    monkeypatch.setitem(mem.state.CONFIG, 'continuity_enabled', False)
    stats = []
    monkeypatch.setattr(mem, '_scribe_stat', lambda pid, reason: stats.append(reason))
    mem._commit_managed_entry(project, wm_upsert={
        'session_id': 'session', 'transcript_path': 'fake-transcript',
        'byte_offset': 12, 'running_summary': 'Previous knowledge'})
    snap = dict(pid=project['id'], sid='session', csid='native', task='task', tf='fake-transcript')
    monkeypatch.setattr(mem, '_scribe_render_delta',
                        lambda path, offset, provider='claude': ('ACTION: new work', 123))
    monkeypatch.setattr(mem, '_scribe_summarize_text', lambda *a: ('New knowledge', 'extracted'))

    def watermark():
        return mem._wm_find(mem._session_log_read(project)[1], 'session')
    return mem, snap, stats, watermark


def test_a_merged_summary_that_mentions_access_later_is_committed(checkpoint, monkeypatch):
    mem, snap, stats, watermark = checkpoint
    monkeypatch.setattr(mem, '_scribe_call', lambda *a: PERMISSION_SUMMARY)
    mem._checkpoint_worker(snap)
    assert 'checkpoint_pending:reduce_incomplete' not in stats
    assert watermark()['byte_offset'] == 123
    assert watermark()['running_summary'] == PERMISSION_SUMMARY[:300]


def test_a_merged_summary_that_opens_with_a_refusal_stays_pending(checkpoint, monkeypatch):
    mem, snap, stats, watermark = checkpoint
    monkeypatch.setattr(mem, '_scribe_call', lambda *a: REFUSAL)
    mem._checkpoint_worker(snap)
    assert 'checkpoint_pending:reduce_incomplete' in stats
    assert watermark()['byte_offset'] == 12
    assert watermark()['running_summary'] == 'Previous knowledge'
