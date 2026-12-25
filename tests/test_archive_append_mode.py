"""ML26 (MC-1179 pass 03, the stated part).

1. `_append_to_archive` appends; it no longer reads the whole archive and
   writes it back. That is safe only because the archive READER collapses a
   repeated line (`_mem_file_units` -> `_dedupe_archive_lines`), which the
   first test here pins end to end: a commit that failed after the archive
   write appends the same lines again on the next commit.
2. An undecodable byte in the archive no longer fails every later eviction
   (the "strict archive read" remainder of ML19).
3. `_memory_search` builds `snippet` and `head` for the hits it returns, not
   for every matching unit.
"""
import importlib

import pytest


def _mem(tmp_data_dir):
    srv = importlib.import_module("server")
    importlib.reload(srv)
    import mc.memory as m
    return m


def _seed(m, p, files=None):
    mp = m._get_memory_path(p)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(m._mem_compose("# Index", [], []), encoding="utf-8")
    for name, text in (files or {}).items():
        (mp.parent / name).write_text(text, encoding="utf-8")
    return mp


def _e(date, task, body):
    return f"- [{date}] **{task}** — {body}"


def _archive_units(m, p):
    mp = m._get_memory_path(p)
    ap = m._get_archive_path(p)
    return [u for u in m._mem_corpus(mp.parent, mp.name, ap.name)
            if u.get('cls') == 'archive']


# ── 1. the reader collapses what a repeated append leaves behind ────────────

def test_a_repeated_append_is_one_unit_to_the_reader(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26dup"}
    _seed(m, p)
    lines = [_e("2026-11-01", "tunnel quota", "alarm fires at 800 tunnels"),
             _e("2026-11-01", "pairing", "phones pair through the seam")]
    m._append_to_archive(p, lines)
    m._append_to_archive(p, lines)          # the commit that ran twice
    raw = m._get_archive_path(p).read_text(encoding="utf-8")
    assert raw.count("alarm fires at 800 tunnels") == 2     # file keeps both
    texts = [u['text'] for u in _archive_units(m, p)]
    assert len([t for t in texts if "alarm fires at 800 tunnels" in t]) == 1
    assert len([t for t in texts if "phones pair through the seam" in t]) == 1


# ── 2. append mode ───────────────────────────────────────────────────────────

def test_first_write_creates_the_file_with_its_header(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26new"}
    _seed(m, p)
    m._append_to_archive(p, [_e("2026-11-01", "t", "alpha")])
    raw = m._get_archive_path(p).read_text(encoding="utf-8")
    assert raw.splitlines()[0] == m._MEM_ARCHIVE_HEADER
    assert raw.count(m._MEM_ARCHIVE_HEADER) == 1
    assert raw.endswith("alpha\n")


def test_append_does_not_read_or_rewrite_the_existing_archive(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26mode"}
    _seed(m, p)
    m._append_to_archive(p, [_e("2026-11-01", "t", "alpha")])
    ap = m._get_archive_path(p)
    rewrites = []
    real = m._atomic_write_text
    monkeypatch.setattr(
        m, '_atomic_write_text',
        lambda path, text, *a, **k: (rewrites.append(str(path)), real(path, text, *a, **k))[1])
    m._append_to_archive(p, [_e("2026-11-02", "t", "beta")])
    assert str(ap) not in rewrites
    raw = ap.read_text(encoding="utf-8")
    assert raw.count(m._MEM_ARCHIVE_HEADER) == 1
    assert [ln for ln in raw.splitlines() if ln.startswith("- [")] == [
        _e("2026-11-01", "t", "alpha"), _e("2026-11-02", "t", "beta")]


def test_an_undecodable_byte_no_longer_fails_the_append(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26bytes"}
    _seed(m, p)
    ap = m._get_archive_path(p)
    ap.write_bytes((m._MEM_ARCHIVE_HEADER + "\n- [2026-10-01] **old** — caf").encode("utf-8")
                   + b"\xe9 au lait\n")
    with pytest.raises(UnicodeDecodeError):
        ap.read_text(encoding="utf-8")       # what the old writer did first
    m._append_to_archive(p, [_e("2026-11-02", "t", "beta")])
    data = ap.read_bytes()
    assert b"caf\xe9 au lait" in data        # nothing already stored is touched
    assert data.rstrip().endswith("beta".encode("utf-8"))


def test_a_torn_last_line_does_not_swallow_the_next_entry(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26torn"}
    _seed(m, p)
    ap = m._get_archive_path(p)
    with open(ap, "w", encoding="utf-8", newline="") as f:
        f.write(m._MEM_ARCHIVE_HEADER + "\n- [2026-10-01] **cut** — half a li")
    m._append_to_archive(p, [_e("2026-11-02", "t", "beta")])
    lines = ap.read_text(encoding="utf-8").splitlines()
    assert "- [2026-10-01] **cut** — half a li" in lines
    assert _e("2026-11-02", "t", "beta") in lines


def test_an_existing_file_without_the_header_gets_it_once(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26legacy"}
    _seed(m, p)
    ap = m._get_archive_path(p)
    ap.write_text("- [2026-09-01] **legacy** — written by hand\n", encoding="utf-8")
    m._append_to_archive(p, [_e("2026-11-02", "t", "beta")])
    m._append_to_archive(p, [_e("2026-11-03", "t", "gamma")])
    raw = ap.read_text(encoding="utf-8")
    assert raw.count(m._MEM_ARCHIVE_HEADER) == 1
    assert raw.index("legacy") < raw.index(m._MEM_ARCHIVE_HEADER) < raw.index("beta")


def test_no_lines_writes_nothing(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26none"}
    _seed(m, p)
    m._append_to_archive(p, [])
    assert not m._get_archive_path(p).exists()


# ── 3. snippets for the returned hits only ───────────────────────────────────

def test_snippet_and_head_are_built_for_returned_hits_only(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26topk"}
    files = {f"note_{i:02d}.md": f"zebra crossing note number {i}\n" + "filler words here " * i
             for i in range(12)}
    _seed(m, p, files)
    expected = m._memory_search(p, "zebra crossing", topk=3, keep_internal=True)
    assert len(expected) == 3

    snips, heads = [], []
    real_snip, real_head = m._mem_snippet, m._head
    monkeypatch.setattr(m, '_mem_snippet',
                        lambda text, terms: (snips.append(1), real_snip(text, terms))[1])
    monkeypatch.setattr(m, '_head',
                        lambda text, n=120: (heads.append(1), real_head(text, n))[1])
    got = m._memory_search(p, "zebra crossing", topk=3, keep_internal=True)
    assert got == expected
    assert len(snips) == 3, f"snippet built for {len(snips)} units, 3 returned"
    assert len(heads) == 3, f"head built for {len(heads)} units, 3 returned"
    for h in got:
        assert h['snippet'] and h['head']
        assert '_text' not in h and '_cover' not in h


def test_public_result_shape_is_unchanged(tmp_data_dir):
    m = _mem(tmp_data_dir)
    p = {"id": "ml26shape"}
    _seed(m, p, {"a.md": "zebra crossing rules\n", "b.md": "zebra stripes\n"})
    hits = m._memory_search(p, "zebra", topk=2)
    assert hits and all(set(h) == {'file', 'score', 'snippet'} for h in hits)
