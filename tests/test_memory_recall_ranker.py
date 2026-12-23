"""Two ranker levers for memory recall (2026-12-23, backlog 72a517c5).

Measured on the live store that day, 44 pinned (fact, question) pairs and 110
held-out ones, delivered in the top 12:

    before                         pinned 30/44   held-out  96/110
    mint length class (ON)         pinned 32/44   held-out  99/110
    + query stopwords (OFF)        pinned 33/44   held-out 100/110

The second lever ships off: it also took two hand-written notes out of reach
of every real task in the 180-task suite. See mc/memory_query.py.

Each test below pins the CAUSE of one lever on a corpus small enough to read,
and asserts the old ordering when that lever is off, so a later change cannot
quietly undo either one.
"""
import ast
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / 'server.py'
SETTINGS = ROOT / 'mc' / 'blueprints' / 'settings_routes.py'

# key -> shipped default. The stopword lever is off until someone decides it.
KEYS = {'bm25_mint_length_class': True, 'memory_query_stopwords': False}


def _mem(tmp_data_dir):
    srv = importlib.import_module("server")
    importlib.reload(srv)
    import mc.memory as m
    return m


def _seed(m, p, files, archive=()):
    mp = m._get_memory_path(p)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(m._mem_compose("# Index", [], []), encoding="utf-8")
    for name, text in files.items():
        (mp.parent / name).write_text(text, encoding="utf-8")
    if archive:
        m._get_archive_path(p).write_text(
            "## Archived Session Log\n" + "\n".join(archive), encoding="utf-8")
    return mp


def _files(hits):
    return [h["file"] for h in hits]


# ── fix 1: auto-written notes are a length class of their own ────────────────

def _mint_corpus():
    """One long hand-written note that is ABOUT quartz calibration, one short
    auto-written note that mentions it once, and forty more short auto-written
    notes about nothing in particular — the live store's proportions in small."""
    filler = "the dashboard renders a panel and the panel shows a list. "
    files = {
        "arch_instrument_overview.md": (
            filler * 12 + "quartz calibration is done at startup. " + filler * 12
            + "the quartz reference drifts, so calibration repeats hourly. "
            + filler * 12 + "quartz faults are logged. " + filler * 6),
        "mint_backlog_done_00000000aa.md": (
            "Closed the ticket about quartz calibration wording in the help page. "
            "Nothing else changed in this pass over the text."),
    }
    for i in range(40):
        files[f"mint_backlog_done_{i:010x}.md"] = (
            f"Closed item {i}. Renamed a button and tidied the label spacing "
            "on the settings screen. No behaviour change in this pass.")
    return files


def test_hand_written_note_is_not_scored_as_overlong_because_mint_notes_are_short(
        tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    p = {"id": "recall_mint"}
    _seed(m, p, _mint_corpus())

    hits = m._memory_search(p, "quartz calibration", topk=3)
    assert _files(hits)[0] == "arch_instrument_overview.md", (
        "the note about the subject lost to a one-mention auto-written note")

    # The switch is the old behaviour, and the old behaviour is the bug.
    monkeypatch.setitem(m.state.CONFIG, "bm25_mint_length_class", False)
    hits = m._memory_search(p, "quartz calibration", topk=3)
    assert _files(hits)[0] == "mint_backlog_done_00000000aa.md"


def test_class_avgdl_gives_mint_notes_their_own_mean(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    units = [{"cls": "topic", "len": 400},
             {"cls": "topic", "len": 600},
             {"cls": "topic", "len": 60, "len_cls": m._MINT_LEN_CLASS},
             {"cls": "topic", "len": 100, "len_cls": m._MINT_LEN_CLASS},
             {"cls": "archive", "len": 30}]
    avg = m._mem_class_avgdl(units)
    assert avg["topic"] == 500
    assert avg[m._MINT_LEN_CLASS] == 80
    assert avg["archive"] == 30

    monkeypatch.setitem(m.state.CONFIG, "bm25_mint_length_class", False)
    avg = m._mem_class_avgdl(units)
    assert avg["topic"] == 290 and m._MINT_LEN_CLASS not in avg


def test_a_mint_note_is_still_a_topic_note_for_every_other_rule(tmp_data_dir):
    """Only the length comparison is split. `cls` drives links, supersession
    and the unattended-origin policy, and must not move."""
    m = _mem(tmp_data_dir)
    mint = m._mem_tokenize_unit("mint_backlog_done_0123456789.md", "closed the item", "topic")
    hand = m._mem_tokenize_unit("arch_overview.md", "how the app is laid out", "topic")
    near = m._mem_tokenize_unit("mint_condition_report.md", "about coins", "topic")
    assert mint and hand and near
    assert mint["cls"] == "topic" and mint["len_cls"] == m._MINT_LEN_CLASS
    assert hand["cls"] == "topic" and "len_cls" not in hand
    # a hand-written note whose name merely starts with "mint" is not one
    assert "len_cls" not in near


def test_unattended_origin_mint_notes_stay_withheld_from_unattended_readers(tmp_data_dir):
    """The read rule is untouched by the length class: same result as before."""
    m = _mem(tmp_data_dir)
    p = {"id": "recall_origin"}
    _seed(m, p, {
        "mint_backlog_done_00000000bb.md": (
            "---\norigin: unattended\n---\nquartz calibration closed by a scheduled run."),
        "arch_instrument_overview.md": "quartz calibration is done at startup.",
    })
    seen = _files(m._memory_search(p, "quartz calibration", topk=5, consumer_unattended=True))
    assert "mint_backlog_done_00000000bb.md" not in seen
    assert "arch_instrument_overview.md" in seen
    assert "mint_backlog_done_00000000bb.md" in _files(
        m._memory_search(p, "quartz calibration", topk=5))


# ── fix 2: function words are not scored ─────────────────────────────────────

def _function_word_corpus():
    """Mostly one-line archive entries, as the live store is. One-liners hold
    few function words, so "how"/"should"/"does" are RARER here than the
    subject word "codex" — which is what made them outvote it."""
    files = {
        "project_codex_allowance.md": (
            "codex allowance was topped up. codex credits were added and the "
            "codex engine is cleared for builds."),
        "feedback_modal_layout.md": (
            "how should this modal resize when the form does not fit. "
            "how should the footer look when this panel does scroll."),
    }
    archive = [f"- [2026-09-{i % 28 + 1:02d}] **codex run {i}** finished, tests green"
               for i in range(60)]
    archive += [f"- [2026-10-{i % 28 + 1:02d}] **cleanup {i}** renamed a label"
                for i in range(140)]
    return files, archive


QUESTION = "how should codex behave when this does"


def test_function_words_do_not_outvote_the_subject_word(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    p = {"id": "recall_stop"}
    files, archive = _function_word_corpus()
    _seed(m, p, files, archive)

    # Off, which is the default: the note that shares five function words with
    # the question beats the note that is about its subject.
    monkeypatch.setitem(m.state.CONFIG, "memory_query_stopwords", False)
    hits = m._memory_search(p, QUESTION, topk=3)
    assert _files(hits)[0] == "feedback_modal_layout.md"

    monkeypatch.setitem(m.state.CONFIG, "memory_query_stopwords", True)
    hits = m._memory_search(p, QUESTION, topk=3)
    assert _files(hits)[0] == "project_codex_allowance.md"
    assert "feedback_modal_layout.md" not in _files(hits), (
        "a note sharing only function words with the question was delivered")


def test_a_question_made_only_of_function_words_still_searches(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    monkeypatch.setitem(m.state.CONFIG, "memory_query_stopwords", True)
    p = {"id": "recall_stop_only"}
    _seed(m, p, {"note_one.md": "what that was about, and why it was there."})
    assert _files(m._memory_search(p, "what was that about", topk=3)) == ["note_one.md"]


def test_content_terms_keeps_order_and_repeats():
    from mc import memory_query as q
    assert q.content_terms(["how", "does", "codex", "use", "the", "codex", "quota"]) == \
        ["codex", "use", "codex", "quota"]
    assert q.content_terms(["what", "was", "that"]) == ["what", "was", "that"]
    assert q.content_terms([]) == []


def test_every_stopword_is_a_token_the_tokenizer_can_emit(tmp_data_dir):
    """A list entry the tokenizer never produces is dead weight that reads as
    coverage — the 28-word position list carries sixteen such entries."""
    m = _mem(tmp_data_dir)
    from mc import memory_query as q
    assert all(m._mem_tokens(w) == [w] for w in q.STOPWORDS)


def test_documents_are_still_tokenized_in_full(tmp_data_dir):
    """Only the QUERY is filtered. Document tokens, and so document length and
    every other consumer of `_mem_tokens`, are unchanged."""
    m = _mem(tmp_data_dir)
    assert m._mem_tokens("how does the codex quota work") == \
        ["how", "does", "the", "codex", "quota", "work"]


# ── both switches are real settings, not comments ────────────────────────────

def _server_defaults():
    tree = ast.parse(SERVER.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == '_load_config':
            for stmt in ast.walk(node):
                if (isinstance(stmt, ast.Assign)
                        and any(getattr(t, 'id', '') == 'defaults' for t in stmt.targets)
                        and isinstance(stmt.value, ast.Dict)):
                    return {k.value: ast.literal_eval(v)
                            for k, v in zip(stmt.value.keys, stmt.value.values)
                            if isinstance(k, ast.Constant)
                            and isinstance(v, ast.Constant)}
    raise AssertionError('could not find _load_config defaults in server.py')


@pytest.mark.parametrize('key', sorted(KEYS))
def test_switch_has_its_shipped_default_and_is_settable(key, tmp_data_dir, monkeypatch):
    assert _server_defaults().get(key) is KEYS[key], f'{key} default moved in server.py'
    assert f"'{key}'" in SETTINGS.read_text(encoding='utf-8'), (
        f'{key} is missing from _CONFIG_EDITABLE_KEYS, so a PUT changes nothing')
    # and the getter's own fallback agrees with server.py when the key is absent
    m = _mem(tmp_data_dir)
    getter = {'bm25_mint_length_class': m._mint_length_class_enabled,
              'memory_query_stopwords': m._query_stopwords_enabled}[key]
    monkeypatch.delitem(m.state.CONFIG, key, raising=False)
    assert getter() is KEYS[key]
