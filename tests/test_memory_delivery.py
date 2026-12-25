"""Delivery telemetry — DAVE_DESIGN §9 phase 4.

The measurement that MC-892's eviction attempt lacked: *which* memory actually
reaches a prompt. These tests pin the four properties the residency decision
will rest on, so a later tweak cannot quietly turn the counters into noise.
"""
import importlib


def _mem(tmp_data_dir):
    srv = importlib.import_module("server")
    importlib.reload(srv)
    import mc.memory as m
    return m


def _seed(m, p, files, archive_lines=None):
    mp = m._get_memory_path(p)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(m._mem_compose("# Index", [], []), encoding="utf-8")
    for name, text in files.items():
        (mp.parent / name).write_text(text, encoding="utf-8")
    if archive_lines:
        (mp.parent / m._get_archive_path(p).name).write_text(
            "\n".join(archive_lines) + "\n", encoding="utf-8")
    return mp


# ── identity: a filename is not an identity for a line class ────────────────

def test_archive_lines_get_distinct_uids_under_one_filename(tmp_data_dir):
    """The core claim. ~2.5k archive lines share one label; keying telemetry on
    the label would credit every line with its neighbours' hits."""
    m = _mem(tmp_data_dir)
    p = {"id": "delivuid"}
    _seed(m, p, {}, archive_lines=[
        "- [2026-08-01] **a** — kestrelword one",
        "- [2026-08-02] **b** — kestrelword two",
    ])
    mp = m._get_memory_path(p)
    units = m._mem_corpus(mp.parent, mp.name, m._get_archive_path(p).name)
    arch = [u for u in units if u["cls"] == "archive"]
    assert len(arch) == 2
    assert arch[0]["file"] == arch[1]["file"]          # same container
    assert arch[0]["uid"] != arch[1]["uid"]            # different claims
    assert all(u["uid"].startswith(u["file"] + "#") for u in arch)


def test_topic_note_uid_survives_an_edit(tmp_data_dir):
    """A note keeps its history when its body changes — it is the same note.
    A LINE does not, because an edited line is a different claim."""
    m = _mem(tmp_data_dir)
    assert m._unit_uid("arch_thing.md", "one", "topic") == \
        m._unit_uid("arch_thing.md", "two", "topic")
    assert m._unit_uid("MEMORY_ARCHIVE.md", "one", "archive") != \
        m._unit_uid("MEMORY_ARCHIVE.md", "two", "archive")


# ── the counters ────────────────────────────────────────────────────────────

def test_read_floor_delivery_is_counted_human_search_is_not(tmp_data_dir):
    """Opt-in per call site. The memory-search box calls the same function, and
    a human looking a note up is not evidence that it earns its residency —
    otherwise anyone can inflate a note's score by searching for it."""
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    p = {"id": "delivcount"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword is the subject of this note"})

    m._memory_search(p, "kestrelword")                      # human search
    assert d.read_stats(p) == {}

    m._memory_search(p, "kestrelword", record="read_floor")  # a real delivery
    st = d.read_stats(p)
    assert st["tasks"] == 1
    assert st["contexts"] == {"read_floor": 1}
    rec = st["units"]["arch_kestrel.md"]
    assert rec["n"] == 1 and rec["cls"] == "topic"
    assert "kestrelword" in rec["head"]

    m._memory_search(p, "kestrelword", record="read_floor")
    st = d.read_stats(p)
    assert st["tasks"] == 2
    assert st["units"]["arch_kestrel.md"]["n"] == 2


def test_task_counter_advances_even_when_nothing_matched(tmp_data_dir):
    """The denominator is what makes a zero readable: never-delivered over
    three tasks is noise, never over three hundred is a demotion."""
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    p = {"id": "delivdenom"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword is the subject"})
    m._memory_search(p, "somethingelseentirely", record="read_floor")
    st = d.read_stats(p)
    assert st["tasks"] == 1
    assert st.get("units") == {}


def test_summary_reports_what_never_arrived(tmp_data_dir):
    """The never-delivered set is the half that matters for demotion, and the
    counters cannot produce it — they only know what did arrive."""
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    p = {"id": "delivnever"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword subject",
                 "arch_dormant.md": "dormantword subject"})
    m._memory_search(p, "kestrelword", record="read_floor")
    s = d.summary(p, m.corpus_uids(p))
    assert s["tasks"] == 1
    assert [r["uid"] for r in s["delivered"]] == ["arch_kestrel.md"]
    assert "arch_dormant.md" in [r["uid"] for r in s["never"]]


# ── never load-bearing ──────────────────────────────────────────────────────

def test_telemetry_can_be_switched_off(tmp_data_dir):
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    from mc import state
    p = {"id": "delivoff"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})
    state.CONFIG["delivery_telemetry_enabled"] = False
    try:
        m._memory_search(p, "kestrelword", record="read_floor")
        assert d.read_stats(p) == {}
    finally:
        state.CONFIG.pop("delivery_telemetry_enabled", None)


def test_a_telemetry_failure_never_costs_the_read_floor(tmp_data_dir, monkeypatch):
    """The floor is the only retrieval channel that actually runs. A counter
    must never be able to take it down."""
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    p = {"id": "delivboom"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})

    def boom(*a, **kw):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(d, "_write", boom)
    hits = m._memory_search(p, "kestrelword", record="read_floor")
    assert [h["file"] for h in hits] == ["arch_kestrel.md"]


def test_internal_keys_never_leak_into_the_public_result(tmp_data_dir):
    """`uid`/`head`/`cls` are bookkeeping. Read-floor callers unpack these."""
    m = _mem(tmp_data_dir)
    p = {"id": "delivshape"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})
    for h in m._memory_search(p, "kestrelword", record="read_floor"):
        assert set(h) <= {"file", "score", "snippet", "via", "link"}


def test_keep_internal_opts_a_caller_into_uid_and_head(tmp_data_dir):
    """MC-964 Step B / RC4: `mc.memory_push` needs an archive HIT's own
    `head` (its line identity) to log which of ~2.5k lines fired — the
    default shape above must stay pinned for every other caller, so this is
    opt-in, not a shape change."""
    m = _mem(tmp_data_dir)
    p = {"id": "delivshape2"}
    _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})
    hits = m._memory_search(p, "kestrelword", keep_internal=True)
    assert hits and hits[0]["uid"] and hits[0]["cls"] == "topic"
    assert "kestrelword" in hits[0]["head"]


# ── ML27: a corrupt sidecar is kept, never written over ─────────────────────

def test_a_corrupt_sidecar_is_moved_aside_before_fresh_counters_are_written(tmp_data_dir):
    """MC-1179 pass 03, ML27. `read_stats` answered {} for a sidecar that did
    not parse and `record` then wrote fresh counters over it: months of
    delivery counts gone, with nothing kept."""
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    p = {"id": "delivcorrupt"}
    mp = _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})
    side = mp.parent / d.STATS_FILE
    torn = '{"tasks": 9175, "units": {"abc": {"n": 4'
    side.write_text(torn, encoding="utf-8")

    m._memory_search(p, "kestrelword", record="read_floor")

    kept = sorted(mp.parent.glob(d.STATS_FILE + ".corrupt-*"))
    assert len(kept) == 1, "the damaged sidecar must be kept"
    assert kept[0].read_text(encoding="utf-8") == torn
    st = d.read_stats(p)
    assert st["tasks"] == 1 and len(st["units"]) == 1     # a fresh store
    assert kept[0].suffix != ".md"      # the note corpus globs *.md


def test_a_sidecar_that_cannot_be_read_is_not_written_over(tmp_data_dir, monkeypatch):
    m = _mem(tmp_data_dir)
    import mc.memory_delivery as d
    from mc import state_file_aside as sfa
    p = {"id": "delivlocked"}
    mp = _seed(m, p, {"arch_kestrel.md": "kestrelword subject"})
    side = mp.parent / d.STATS_FILE
    good = '{"tasks": 7, "units": {}}'
    side.write_text(good, encoding="utf-8")

    def locked(path):
        raise sfa.StateFileUnreadable(side, "read failed (simulated lock)", corrupt=False)

    monkeypatch.setattr(sfa, "load", locked)
    hits = m._memory_search(p, "kestrelword", record="read_floor")
    assert hits, "telemetry must never cost the read floor"
    assert side.read_text(encoding="utf-8") == good
    assert not list(mp.parent.glob(d.STATS_FILE + ".corrupt-*"))
