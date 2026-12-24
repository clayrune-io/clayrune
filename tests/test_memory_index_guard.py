"""MC-1266: the always-loaded index limits itself.

Every line added to MEMORY.md goes through `mc.memory_index_guard`:
stamped `[date auto]`, held to 200 bytes, never a repeat, and, over budget,
the oldest stamped lines move to a fold file while hand-curated lines stay.

The four `test_condense_*` tests at the top drive the real writer
(`mc.memory._condense_apply`) and fail on the code before this change, one
for each rule plus the curated-line guarantee. Everything runs against a
throwaway data dir; no project here has a `project_path`, so no index
outside tmp is ever resolved.
"""
import importlib

import pytest

import mc.memory_index_guard as g

DAY = '2026-12-17'
# Longer than the 40 bytes of room the `_full_index` tests leave.
NEW = 'MC-1263 chat rail cache: cached chats show in 38 ms (af02599d).'


def EVERY(_line):
    """A fold gate that lets every stamped line move (MC-892 U1: the fold is
    closed unless a caller or `index_fold_gate` opens it)."""
    return True


@pytest.fixture(autouse=True)
def _fixed_day(monkeypatch):
    monkeypatch.setattr(g, 'today', lambda: DAY)


@pytest.fixture
def ungated(monkeypatch):
    """`index_fold_gate: ungated`, the fold as MC-1266 shipped it."""
    monkeypatch.setitem(g.state.CONFIG, 'index_fold_gate', 'ungated')


def _mem(tmp_data_dir):
    srv = importlib.import_module("server")
    importlib.reload(srv)
    import mc.memory as m
    return m


def _seed(m, pid, curated, entries):
    p = {"id": pid}
    mp = m._get_memory_path(p)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(m._mem_compose(curated, entries, []), encoding="utf-8")
    return p, mp


def _fold(m, entries, heading, pointers):
    return {"entry_decisions": [
        {"id": m._sha8(e), "action": "fold", "fold_into": heading,
         "pointer_line": pl} for e, pl in zip(entries, pointers)],
        "curated_rewrite": None}


def _lines(mp):
    return mp.read_text(encoding="utf-8").splitlines()


# ── the writer itself: one failing-before test per rule ──────────────────────

def test_condense_pointer_over_200_bytes_is_shortened_and_kept_whole(tmp_data_dir, monkeypatch):
    """Rule 1. Before: a 300-byte pointer line went into the index as it was."""
    m = _mem(tmp_data_dir)
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", 24 * 1024)
    e = "- [2026-12-17] **payload** — list slimmed"
    p, mp = _seed(m, "capline", "# Index\n\n## Architecture\n- [Old](old.md) — hook", [e])
    pointer = ("- [2026-12-17] Conversation list payload slimmed from 4.8MB to "
               "289KB over 500 rows (MC-1257, 1c1a0845); " + "the default API "
               "still returns full records and transcripts load only when a "
               "chat opens; " * 2 + "see [Payload note](payload_note.md)")
    assert g.nbytes(pointer) > 300

    st = m._condense_apply(p, _fold(m, [e], "## Architecture", [pointer]))

    lines = _lines(mp)
    assert max(g.nbytes(ln) for ln in lines) <= g.LINE_BYTE_CAP
    assert st["folded"] == 1 and st["fold_shortened"] == 1
    short = next(ln for ln in lines if "Conversation list payload" in ln)
    assert short.startswith(f"- [{DAY} auto] ")
    assert "[Payload note](payload_note.md)" in short      # the pointer is kept
    assert lines[lines.index("## Architecture") + 1] == short
    # Nothing was lost: the whole line is in the fold file, linked from the index.
    fold = g.fold_path_for(mp)
    assert g.stamp(pointer) in fold.read_text(encoding="utf-8")
    assert g.has_pointer(mp.read_text(encoding="utf-8"), fold.name)


def test_condense_reworded_same_day_line_is_not_added_twice(tmp_data_dir, monkeypatch):
    """Rule 2. Before: only a byte-identical line was a repeat, so the two
    2026-11-10 MC-1166 lines both landed (82% of their content words shared)."""
    m = _mem(tmp_data_dir)
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", 24 * 1024)
    first = ("- [2026-11-10] MC-1166 delegation_waiting: empty handoff_boundary "
             "rows never verify, so the banner said waiting forever (e1fec742).")
    again = ("- [2026-11-10] MC-1166 handoff: empty handoff_boundary rows never "
             "verify, and the delegation banner said waiting forever.")
    other = ("- [2026-11-10] Test stubs must mirror SDK internals such as "
             "_read_only or tests pass only through monkeypatching (156b5dbd).")
    es = ["- [2026-11-10] **a** — x", "- [2026-11-10] **b** — y",
          "- [2026-11-10] **c** — z"]
    p, mp = _seed(m, "dupline", "# Index\n\n## Gotchas", es)

    st = m._condense_apply(p, _fold(m, es, "## Gotchas", [first, again, other]))

    text = mp.read_text(encoding="utf-8")
    assert text.count("handoff_boundary") == 1        # the reworded one stayed out
    assert "delegation_waiting" in text               # the first one is the one kept
    assert "Test stubs must mirror" in text           # a different fact, same day: kept
    assert st["fold_duplicate"] == 1 and st["folded"] == 3
    # The raw entries all reached the archive regardless.
    arch = m._get_archive_path(p).read_text(encoding="utf-8")
    assert all(e in arch for e in es)


def _full_index(n_auto=6):
    """An index a few bytes under a 2,000 B budget: curated lines, one of them
    in the dated shape and older than everything, plus `n_auto` stamped lines."""
    curated = [
        "# Memory Index", "",
        "## Decisions",
        "- [2026-01-05] Ron: the free tier stays free; revisit only with adoption data.",
        "- [Free tier](decision_free_tier.md) — why monetization is deferred.",
        "", "## Gotchas",
    ]
    auto = [f"- [2026-0{i + 3}-10 auto] MC-{900 + i} gotcha number {i}: "
            + ("detail%d " % i * 14).strip() for i in range(n_auto)]
    pad = "- [Padding](pad.md) — " + "p" * 400
    return "\n".join(curated + auto + ["", "## Reference", pad]), auto


def test_condense_over_budget_moves_oldest_stamped_lines_and_keeps_the_new_one(tmp_data_dir, monkeypatch):
    """Rule 3. Before: at the budget the NEW pointer was rolled back and every
    old line stayed, so the index could only ever be emptied by hand."""
    m = _mem(tmp_data_dir)
    curated, auto = _full_index()
    budget = g.nbytes(curated) + 40                   # no room for one more line
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", budget)
    monkeypatch.setitem(m.state.CONFIG, "index_fold_gate", "ungated")     # MC-892 U1: closed by default
    e = "- [2026-12-17] **new** — fact"
    p, mp = _seed(m, "foldproj", curated, [e])
    pointer = "- [2026-12-17] MC-1263 chat rail cache: cached chats show in 38 ms (af02599d)."

    st = m._condense_apply(p, _fold(m, [e], "## Gotchas", [pointer]))

    text = mp.read_text(encoding="utf-8")
    assert f"- [{DAY} auto] MC-1263 chat rail cache" in text   # the new line is in
    assert st["folded"] == 1 and st["fold_downgraded"] == 0
    assert g.nbytes(text.rstrip("\n")) <= budget
    moved = [a for a in auto if a not in text]
    assert moved and moved == auto[:len(moved)]       # oldest first, no gaps
    assert st["index_lines_folded_out"] == len(moved)
    fold_text = g.fold_path_for(mp).read_text(encoding="utf-8")
    assert all(a in fold_text for a in moved)         # unchanged, not deleted
    assert "### Gotchas" in fold_text                 # under the heading they left
    assert text.count(f"]({g.fold_path_for(mp).name})") == 1   # one pointer left


def test_curated_lines_survive_an_over_budget_fold(tmp_data_dir, monkeypatch):
    """A hand-curated line is never moved or rewritten, whatever its shape or
    age, and when only curated lines are left the new line is what stays out."""
    m = _mem(tmp_data_dir)
    curated, auto = _full_index()
    hand = [ln for ln in curated.splitlines() if ln and ln not in auto]
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", g.nbytes(curated) + 40)
    monkeypatch.setitem(m.state.CONFIG, "index_fold_gate", "ungated")     # MC-892 U1: closed by default
    e = "- [2026-12-17] **new** — fact"
    p, mp = _seed(m, "curproj", curated, [e])
    m._condense_apply(p, _fold(m, [e], "## Gotchas",
                               ["- [2026-12-17] a new machine-written line"]))

    after = _lines(mp)
    for ln in hand:                 # incl. the 2026-01-05 dated line, the oldest of all
        assert ln in after, ln
    assert [ln for ln in after if ln in hand] == hand          # same order
    fold_text = g.fold_path_for(mp).read_text(encoding="utf-8")
    assert "2026-01-05" not in fold_text

    # Now an index with no stamped line at all, already at its budget.
    only_hand = "\n".join(hand)
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", g.nbytes(only_hand) + 10)
    e2 = "- [2026-12-17] **newer** — fact"
    p2, mp2 = _seed(m, "curproj2", only_hand, [e2])
    st = m._condense_apply(p2, _fold(m, [e2], "## Gotchas",
                                     ["- [2026-12-17] one more machine line"]))
    assert _lines(mp2) == hand                                 # byte for byte
    assert st["folded"] == 0 and st["fold_downgraded"] == 1
    assert not g.fold_path_for(mp2).exists()
    assert e2 in m._get_archive_path(p2).read_text(encoding="utf-8")


# ── the marker ───────────────────────────────────────────────────────────────

def test_stamp_shapes():
    assert g.stamp("- [2026-11-10] MC-1166 x") == "- [2026-11-10 auto] MC-1166 x"
    assert g.stamp("[Title](a.md) — hook") == f"- [{DAY} auto] [Title](a.md) — hook"
    assert g.stamp("* plain fact") == f"- [{DAY} auto] plain fact"
    # A link whose label is a date is a pointer, not a date stamp.
    assert g.stamp("- [2026-10-07](x.md) y") == f"- [{DAY} auto] [2026-10-07](x.md) y"
    # Idempotent; a future date is pulled back; line breaks are flattened.
    assert g.stamp("- [2026-11-10 auto] x") == "- [2026-11-10 auto] x"
    assert g.stamp("- [2031-01-01] x") == f"- [{DAY} auto] x"
    assert g.stamp("a\nb") == f"- [{DAY} auto] a b"
    assert g.stamp("  ") is None and g.stamp("- ") is None


def test_only_the_stamp_makes_a_line_movable():
    assert g.is_auto("- [2026-11-10 auto] x") == ("2026-11-10", "x")
    for curated in ("- [2026-11-10] x",                 # dated, typed by a person
                    "- [Title](a.md) — hook", "## Heading", "prose auto",
                    "- [2026-11-10 Auto] x", "- [auto] x", "- auto x"):
        assert g.is_auto(curated) is None, curated


def test_removing_the_stamp_pins_a_line():
    old = "- [2026-01-01 auto] oldest machine line" + " w" * 30
    pinned = old.replace(" auto]", "]")
    newer = "- [2026-06-01 auto] newer machine line" + " w" * 30
    # The fold pointer is already there, so moving one line is a net saving.
    index = "\n".join(["## H", pinned, newer, g.fold_pointer()])
    res = g.plan(index, ["fresh"], budget=g.nbytes(index) + 10, date=DAY,
                 may_fold=EVERY)
    assert pinned in res.text and newer not in res.text
    assert res.folded == [("H", newer)]


def test_a_stamped_line_inside_a_code_fence_is_not_moved():
    fenced = "- [2026-01-01 auto] example inside a fence" + " w" * 30
    index = "\n".join(["## H", "```", fenced, "```"])
    res = g.plan(index, ["fresh"], budget=g.nbytes(index) + 10, date=DAY,
                 may_fold=EVERY)
    assert res.folded == [] and res.added == [] and res.text == index


# ── rule 1: the line limit ───────────────────────────────────────────────────

def test_shorten_keeps_links_and_cuts_on_a_word():
    line = g.stamp("- [2026-12-17] " + "alpha beta gamma delta " * 14
                   + "[Note](note_file.md) and [[other-note]] tail text")
    short = g.shorten(line)
    assert g.nbytes(short) <= g.LINE_BYTE_CAP < g.nbytes(line)
    assert short.startswith("- [2026-12-17 auto] alpha beta")
    assert short.endswith(" ... [Note](note_file.md) [[other-note]]")
    head = short.split(" ...")[0]
    assert head.split()[-1] in ("alpha", "beta", "gamma", "delta")   # whole word
    assert g.shorten(short) == short                                # stable


def test_shorten_counts_bytes_not_characters():
    line = g.stamp("é" * 300)
    short = g.shorten(line)
    assert g.nbytes(short) <= g.LINE_BYTE_CAP
    short.encode("utf-8").decode("utf-8")              # no split character


def test_a_line_that_is_all_links_is_refused_not_cut():
    line = g.stamp(" ".join(f"[n{i}](some_long_note_name_{i}.md)" for i in range(12)))
    assert g.shorten(line) is None
    res = g.plan("## H", [line], budget=10_000, date=DAY)
    assert res.too_long == [line] and not res.changed and res.text == "## H"


def test_a_line_within_the_limit_is_not_touched():
    line = g.stamp("x" * 150)
    assert g.shorten(line) == line
    res = g.plan("", [line], budget=10_000, date=DAY)
    assert res.added == [line] and res.shortened == [] and res.text == line


# ── rule 2: repeats ──────────────────────────────────────────────────────────

def test_duplicate_rules():
    have = ["## Gotchas",
            "- [2026-11-10] MC-1166 delegation_waiting: empty handoff_boundary "
            "rows never verify, so the banner said waiting forever (e1fec742).",
            "- [Free tier](decision_free_tier.md) — why monetization is deferred."]
    same_day = g.stamp("- [2026-11-10] MC-1166 handoff: empty handoff_boundary rows "
                       "never verify, and the delegation banner said waiting forever.")
    assert g.find_duplicate(same_day, have) == have[1]
    # The same wording on another day is a separate occasion.
    assert g.find_duplicate(same_day.replace("11-10", "11-24"), have) is None
    # The same text is a repeat whatever the date or stamp.
    assert g.find_duplicate(
        g.stamp("[Free tier](decision_free_tier.md) — why monetization is deferred."),
        have) == have[2]
    # A different fact that shares a date and a few words is not.
    assert g.find_duplicate(g.stamp(
        "- [2026-11-10] Delegation report banner fixed: rows from before the "
        "boundary field existed now show grey and offer no Retry."), have) is None
    # Too few words for a ratio to mean anything.
    assert g.find_duplicate(g.stamp("- [2026-11-10] MC-1166 handoff"), have) is None


def test_a_batch_cannot_repeat_itself():
    res = g.plan("## H", ["one fact about widgets", "one fact about widgets"],
                 budget=10_000, date=DAY)
    assert len(res.added) == 1 and len(res.duplicates) == 1


# ── rule 3: folding ──────────────────────────────────────────────────────────

def test_fold_aims_at_the_target_not_just_the_budget():
    index, auto = _full_index()
    budget = g.nbytes(index) + 40
    tight = g.plan(index, [NEW], budget=budget, date=DAY, may_fold=EVERY)
    roomy = g.plan(index, [NEW], budget=budget, target=budget - 600, date=DAY,
                   may_fold=EVERY)
    assert len(roomy.folded) > len(tight.folded) >= 1
    assert g.nbytes(roomy.text) <= budget - 600
    assert [ln for _h, ln in roomy.folded] == auto[:len(roomy.folded)]


def test_under_budget_nothing_moves():
    index, auto = _full_index()
    res = g.plan(index, [NEW], budget=g.nbytes(index) + 5000, date=DAY)
    assert res.folded == [] and all(a in res.text for a in auto)
    assert not g.has_pointer(res.text)


def test_require_fit_changes_nothing_when_the_new_line_cannot_stay():
    index = "## H\n- hand-curated only"
    res = g.plan(index, ["x" * 150], budget=g.nbytes(index) + 20, date=DAY,
                 require_fit=True)
    assert not res.changed and res.text == index
    assert len(res.no_room) == 1
    assert res.over_budget[1] == g.nbytes(index) + 20 and res.over_budget[2] > 0


def test_fold_file_is_append_only_and_skips_lines_it_holds():
    first = g.fold_file_text("", [("Gotchas", "- [2026-03-10 auto] a")],
                             ["- [2026-12-17 auto] long original"], DAY, "HEAD\n")
    assert first.startswith("HEAD\n")
    assert "## Folded 2026-12-17\n\n### Gotchas\n- [2026-03-10 auto] a" in first
    assert "## Stored whole 2026-12-17\n\n- [2026-12-17 auto] long original" in first
    # A re-run after a crash (same lines again) adds nothing.
    assert g.fold_file_text(first, [("Gotchas", "- [2026-03-10 auto] a")],
                            ["- [2026-12-17 auto] long original"], DAY) == first
    second = g.fold_file_text(first, [("", "- [2026-04-10 auto] b")], [], "2026-12-18")
    assert second.startswith(first.rstrip("\n"))
    assert "## Folded 2026-12-18\n\n### No heading\n- [2026-04-10 auto] b" in second


# ── crash safety (MC-1085) ───────────────────────────────────────────────────

def test_fold_file_is_written_before_the_index_and_atomically(tmp_path, monkeypatch, ungated):
    index, auto = _full_index()
    fold = tmp_path / g.FOLD_FILE
    writes = []
    real = g._atomic_write_text
    monkeypatch.setattr(g, "_atomic_write_text",
                        lambda path, text: (writes.append(path.name), real(path, text)))
    res = g.guarded_append(index, [NEW], fold_path=fold,
                           budget=g.nbytes(index) + 40, project_id="t", log=None)
    # By the time the caller has text to write, the fold file is on disk.
    assert writes == [g.FOLD_FILE] and res.fold_file == g.FOLD_FILE
    assert all(ln in fold.read_text(encoding="utf-8") for _h, ln in res.folded)
    assert not list(tmp_path.glob(".*tmp*"))           # no stranded temp file
    assert fold.read_text(encoding="utf-8").startswith("---\n")
    assert "origin: unattended" in fold.read_text(encoding="utf-8")


def test_crash_between_the_two_writes_loses_and_repeats_nothing(tmp_path, ungated):
    """The fold file is written, the index write never happens. The next call
    sees the same index, moves the same lines, and the file holds each once."""
    index, auto = _full_index()
    fold = tmp_path / g.FOLD_FILE
    kw = dict(fold_path=fold, budget=g.nbytes(index) + 40, project_id="t", log=None)
    one = g.guarded_append(index, [NEW], **kw)
    after_first = fold.read_text(encoding="utf-8")
    two = g.guarded_append(index, [NEW], **kw)       # index was never written
    assert two.folded == one.folded and two.text == one.text
    assert fold.read_text(encoding="utf-8") == after_first
    for _h, ln in one.folded:
        assert after_first.count(ln) == 1


def test_nul_bytes_refuse_the_whole_call(tmp_path, ungated):
    index, _auto = _full_index()
    fold = tmp_path / g.FOLD_FILE
    kw = dict(fold_path=fold, budget=g.nbytes(index) + 40, project_id="t", log=None)
    bad = index + "\x00\x00"
    res = g.guarded_append(bad, [NEW], **kw)
    assert res.error and not res.changed and res.text == bad and not fold.exists()
    # A zero-filled fold file is not appended to, and the index is left alone.
    fold.write_bytes(b"\x00" * 512)
    res = g.guarded_append(index, [NEW], **kw)
    assert res.error and not res.changed and res.text == index
    assert fold.read_bytes() == b"\x00" * 512


def test_a_failed_fold_write_leaves_the_index_text_unchanged(tmp_path, monkeypatch, ungated):
    index, _auto = _full_index()

    def boom(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(g, "_atomic_write_text", boom)
    logged = []
    res = g.guarded_append(index, [NEW], fold_path=tmp_path / g.FOLD_FILE,
                           budget=g.nbytes(index) + 40, project_id="t",
                           log=logged.append)
    assert res.error == "disk full" and not res.changed and res.text == index
    assert any("guarded append failed" in ln for ln in logged)


def test_fold_file_name_follows_the_index_file(tmp_path):
    assert g.fold_path_for(tmp_path / "MEMORY.md").name == "index_folded_lines.md"
    # The fallback index dir is shared by projects, so the stem is carried.
    assert g.fold_path_for(tmp_path / "proj.md").name == "proj_index_folded_lines.md"
    assert g.nbytes(g.fold_pointer("proj_index_folded_lines.md")) <= g.LINE_BYTE_CAP


# ── MC-892 U1: the fold is closed until a delivery verdict allows it ─────────

def test_with_no_verdict_no_stamped_line_folds_and_the_new_line_is_refused():
    """Before: over budget, the oldest stamped lines moved to the fold file
    with no check that anything else would deliver them."""
    index, auto = _full_index()
    res = g.plan(index, [NEW], budget=g.nbytes(index) + 40, date=DAY)
    assert res.folded == [], 'a stamped line moved with no verdict'
    assert res.added == [] and not res.changed and res.text == index
    assert len(res.no_room) == 1 and "MC-1263 chat rail cache" in res.no_room[0]
    assert [ln for _h, ln in res.fold_blocked] == auto
    assert not g.has_pointer(res.text), 'a pointer was left to a file nothing went to'


def test_may_fold_lets_only_the_lines_it_names_move():
    """Two lines, because one does not pay for the pointer plus the new line."""
    index, auto = _full_index()
    named = (auto[2], auto[4])
    res = g.plan(index, [NEW], budget=g.nbytes(index) + 40, date=DAY,
                 may_fold=lambda line: line in named)
    assert res.folded == [("Gotchas", auto[2]), ("Gotchas", auto[4])]
    assert all(a in res.text for a in auto if a not in named)
    assert [ln for _h, ln in res.fold_blocked] == [a for a in auto if a not in named]
    assert len(res.added) == 1


def test_an_allowed_line_that_frees_too_little_moves_nothing():
    """One allowed line is less than the pointer it would need: no move, no
    new line, the index byte for byte as it was."""
    index, auto = _full_index()
    res = g.plan(index, [NEW], budget=g.nbytes(index) + 40, date=DAY,
                 may_fold=lambda line: line == auto[2])
    assert res.text == index and res.folded == [] and res.added == []
    assert len(res.no_room) == 1


def test_a_closed_gate_does_not_take_room_from_a_line_that_fits():
    """Nothing needs to fold, so the gate is never asked and nothing is blocked."""
    index, auto = _full_index()
    res = g.plan(index, [NEW], budget=g.nbytes(index) + 5000, date=DAY)
    assert len(res.added) == 1 and res.fold_blocked == [] and res.no_room == []


@pytest.mark.parametrize('value, folds', [
    (None, False),             # key absent: closed
    ('closed', False),
    ('verdict', False),        # no verdict was given, so nothing passes
    ('ungated', True),
    ('UNGATED ', True),
    ('open', False),           # an unknown word is not permission
    (True, False),
])
def test_the_gate_setting_decides_and_defaults_to_closed(tmp_path, monkeypatch, value, folds):
    index, auto = _full_index()
    if value is None:
        monkeypatch.delitem(g.state.CONFIG, 'index_fold_gate', raising=False)
    else:
        monkeypatch.setitem(g.state.CONFIG, 'index_fold_gate', value)
    fold = tmp_path / g.FOLD_FILE
    logged = []
    res = g.guarded_append(index, [NEW], fold_path=fold,
                           budget=g.nbytes(index) + 40, project_id="t",
                           log=logged.append)
    assert bool(res.folded) is folds
    assert fold.exists() is folds
    if folds:
        assert len(res.added) == 1
        return
    assert res.text == index and not res.changed and not res.error
    assert len(res.no_room) == 1
    refusal = [ln for ln in logged if 'not added' in ln]
    assert len(refusal) == 1, logged
    assert 'index_fold_gate' in refusal[0] and f'{len(auto)} stamped line' in refusal[0]
    assert 'hand-curated' not in refusal[0], 'the refusal blamed hand-curated lines'


def test_a_verdict_is_used_only_in_verdict_mode(tmp_path, monkeypatch):
    """`closed` stays closed whatever a caller passes; `verdict` asks it."""
    index, auto = _full_index()
    kw = dict(fold_path=tmp_path / g.FOLD_FILE, budget=g.nbytes(index) + 40,
              project_id="t", log=None, may_fold=lambda line: line in auto[:2])
    monkeypatch.setitem(g.state.CONFIG, 'index_fold_gate', 'closed')
    assert g.guarded_append(index, [NEW], **kw).folded == []
    monkeypatch.setitem(g.state.CONFIG, 'index_fold_gate', 'verdict')
    assert g.guarded_append(index, [NEW], **kw).folded == [
        ("Gotchas", auto[0]), ("Gotchas", auto[1])]


def test_condense_with_the_gate_closed_keeps_every_stamped_line(tmp_data_dir, monkeypatch):
    """The real writer, default settings: the new pointer is the one left out,
    its entry is in the archive, and no fold file appears."""
    m = _mem(tmp_data_dir)
    monkeypatch.delitem(m.state.CONFIG, "index_fold_gate", raising=False)
    curated, auto = _full_index()
    monkeypatch.setitem(m.state.CONFIG, "index_byte_budget", g.nbytes(curated) + 40)
    e = "- [2026-12-17] **new** — fact"
    p, mp = _seed(m, "closedproj", curated, [e])
    pointer = "- [2026-12-17] MC-1263 chat rail cache: cached chats show in 38 ms (af02599d)."

    st = m._condense_apply(p, _fold(m, [e], "## Gotchas", [pointer]))

    text = mp.read_text(encoding="utf-8")
    assert all(a in text for a in auto), 'a stamped line left the index'
    assert "MC-1263 chat rail cache" not in text
    assert st["folded"] == 0 and st["fold_downgraded"] == 1
    assert st["index_lines_folded_out"] == 0
    assert not g.fold_path_for(mp).exists()
    assert e in m._get_archive_path(p).read_text(encoding="utf-8")
