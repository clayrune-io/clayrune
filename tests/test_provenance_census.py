"""MC-916 U0: the memory provenance census and its precision gate.

`tools/memory-eval/provenance_census.py` counts how much of a memory vault
asserts a present state of the system (a "volatile claim"), draws a seeded
sample of what it flagged for a person to grade, and scores the graded sheet
against the 0.9 precision gate in docs/MEMORY_PROVENANCE_SPEC.md section 15.

What these tests pin:
  * the recorded bug: a case-insensitive `ON\\b` matched the word "on" and
    flagged 67% of the archive (spec 1.3). Prose "on" must never be a state;
  * event versus state (spec 4.2): "committed abc on X" is history, "abc is
    local only" is state;
  * the same seed draws the same sheet, byte for byte;
  * the scoring arithmetic, and that an unfinished sheet has no precision;
  * a run leaves the memory directory byte-identical;
  * the classifier is `mc/memory_claims.py` (U1), imported, never copied. Its
    own rules are tested in tests/test_memory_claims.py.

Every fixture is invented text. No real memory is read.
"""
import hashlib
import importlib
import json
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
EVAL_DIR = PROJECT_ROOT / 'tools' / 'memory-eval'

KEYS = ['scribe_checkpoint_enabled', 'condense_mode', 'read_floor_topk', 'port']


@pytest.fixture(scope='module')
def pc():
    if str(EVAL_DIR) not in sys.path:
        sys.path.insert(0, str(EVAL_DIR))
    return importlib.import_module('provenance_census')


@pytest.fixture(scope='module')
def key_rules(pc):
    return pc.config_rules(KEYS)


def _classes(pc, key_rules, sentence):
    return sorted({h.cls for h in pc.classify(sentence, key_rules)})


# ── the recorded bug ────────────────────────────────────────────────────────

ON_IN_PROSE = [
    'Worked on the settings page and shipped it on master.',
    'Committed abc1234 on branch feature/x and moved on to the next item.',
    'The toggle is on the settings page, under Agent.',
    'Merged the scribe_checkpoint_enabled work on master.',
    'The scribe_checkpoint_enabled key is on the editable list.',
    'Turned the light off the main path and carried on with the review.',
    'Notes on the server and on the tunnel were moved to the docs folder.',
]


@pytest.mark.parametrize('sentence', ON_IN_PROSE)
def test_the_word_on_in_prose_is_not_a_state(pc, key_rules, sentence):
    # The first census's pattern does match these: the fixture is the bug.
    assert re.search(r'\b(?:ON|OFF)\b', sentence, re.I)
    assert pc.classify(sentence, key_rules) == []


def test_on_as_a_value_still_counts(pc, key_rules):
    assert _classes(pc, key_rules, 'scribe_checkpoint_enabled is on.') == ['config']
    assert _classes(pc, key_rules, 'Shipped behind scribe_checkpoint_enabled (ON).') == ['config']
    assert _classes(pc, key_rules, 'The flag is OFF by default.') == ['config']


# ── event versus state ──────────────────────────────────────────────────────

EVENT_STATE_PAIRS = [
    ('Committed abc1234 on branch feature/x.', 'abc1234 is local only.', 'vcs'),
    ('Merged abc1234 into master and pushed.', 'Commit abc1234 is merged but not pushed.', 'vcs'),
    ('Restarted the server after the fix.', 'The server needs a restart to load the fix.', 'runtime'),
    ('Installed the widget CLI during setup.', 'The widget CLI is not installed.', 'install'),
    ('Published the release notes for v2.4.6.', 'v2.4.6 is the latest release.', 'deploy'),
    ('Rotated the deploy token on Tuesday.', 'The deploy token is expired.', 'account'),
]


@pytest.mark.parametrize('event,state,cls', EVENT_STATE_PAIRS)
def test_an_event_is_durable_and_a_state_is_volatile(pc, key_rules, event, state, cls):
    assert pc.classify(event, key_rules) == []
    assert _classes(pc, key_rules, state) == [cls]


CLASS_EXAMPLES = {
    'config': ['condense_mode=structured was read from the live config.',
               'read_floor_topk is set to 6.', 'The feature is default-on.'],
    'vcs': ['Branch feature/x is 3 commits ahead of master.',
            'The fix sits on its own branch.', 'The branch has unpushed work.'],
    'runtime': ['The server is still running old code.', 'The tunnel daemon is down.',
                'PID 4512 holds the lock.'],
    'install': ['The codex CLI is now on 0.158.0.', 'Playwright is missing.'],
    'account': ['The vault is locked.', 'The weekly limit is reached.',
                'The browser profile is still signed in.'],
    'deploy': ['The build is stuck in App Store review.', 'The site still shows old pricing.',
               'The new installer is not yet released.'],
}


@pytest.mark.parametrize('cls', sorted(CLASS_EXAMPLES))
def test_every_class_flags_its_examples(pc, key_rules, cls):
    for sentence in CLASS_EXAMPLES[cls]:
        assert cls in _classes(pc, key_rules, sentence), sentence


NOT_ASSERTIONS = [
    'When the vault is locked the route returns 423.',           # how code behaves
    'If the server is down the poller backs off.',               # a condition
    'Is the server running old code?',                           # a question
    'The server was running old code, so the fix did not take.',  # history
    'The branch must not be pushed before review.',              # an instruction
    'He wrote "the vault is locked" in the ticket.',             # somebody's words
    'The p95 is 1.53 s on the release build.',                   # a number, not a version
]


@pytest.mark.parametrize('sentence', NOT_ASSERTIONS)
def test_a_condition_a_question_or_history_is_not_flagged(pc, key_rules, sentence):
    assert pc.classify(sentence, key_rules) == []


def test_a_one_word_key_is_not_a_config_anchor(pc, key_rules):
    assert pc.classify('The port=5199 default is kept for old installs.', key_rules) == []
    assert pc.classify('condense_mode is the setting that picks the writer.', key_rules) == []


def test_every_config_key_in_the_source_is_recognised(pc):
    keys = [k for k in pc.config_keys_from_source(PROJECT_ROOT) if '_' in k]
    assert len(keys) > 50, 'the config registry was not found in source'
    rules = pc.config_rules(keys)
    missed = [k for k in keys if 'config' not in {h.cls for h in pc.classify(f'{k}=true', rules)}]
    assert missed == []


# ── a synthetic vault ───────────────────────────────────────────────────────

ARCHIVE = """## Archived Session Log
- [2026-01-02] **Is the server running old code** _(live)_ — Rebuilt the widget cache. abc1234 is local only.
- [2026-01-03] **Tidy the docs** — Moved three files on the docs shelf; nothing else changed in this pass.
- [2026-01-04] **Ship the widget** _(live)_ — Merged abc1234 into master and pushed.
continuation line says the server needs a restart to load it.
- [2026-01-09] **Context: the widget mail is live (abc1234 done). tools/widget.py
"""
SESSION_LOG = """<!-- clayrune:managed:begin -->
## Session Log
- [2026-01-05] **Check the vault** _(live)_ — The vault is locked; mail went out another way.
<!-- clayrune:wm:aaa {"note":"the server is down"} -->
<!-- clayrune:managed:end -->
"""
INDEX = """# Index
- [Widget notes](topic_widget.md) — how the widget cache is built.
- [2026-01-06] Widget fix def5678 is local only, no push yet.
- Ron prefers short replies on the phone.
"""
TOPIC = """---
name: topic-widget
description: "How the widget cache is built, and why it is rebuilt on start."
---
The cache is rebuilt on start. The widget CLI is not installed on the build box.

```
the server is down inside a code fence
```
"""
MINT = """---
name: mint-backlog-done-1
description: "Backlog item closed: the widget page is not yet released ..."
origin: unattended
---
**Trigger:** backlog_done
**Date:** 2026-01-07T00:00:00Z

The widget page is not yet released. Smoke was stale, not a product bug.
"""
POSITION = """---
name: widgetcolour
subject: "Widget colour"
position: "adopted: the widget stays orange"
reason: "Ron picked orange after seeing both; the blue build is not deployed anywhere."
expires_when: Ron asks for blue, or the server is down
decided: 2026-01-08
---
"""


@pytest.fixture
def vault(tmp_path):
    d = tmp_path / 'memory'
    d.mkdir()
    (d / 'MEMORY_ARCHIVE.md').write_text(ARCHIVE, encoding='utf-8')
    (d / 'SESSION_LOG.md').write_text(SESSION_LOG, encoding='utf-8')
    (d / 'MEMORY.md').write_text(INDEX, encoding='utf-8')
    (d / 'topic_widget.md').write_text(TOPIC, encoding='utf-8')
    (d / 'mint_backlog_done_1.md').write_text(MINT, encoding='utf-8')
    (d / 'position_widgetcolour.md').write_text(POSITION, encoding='utf-8')
    (d / 'delivery_stats.json').write_text('{"n": 1}', encoding='utf-8')
    return d


def _fingerprint(directory):
    return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(directory.iterdir())}


def test_the_census_counts_units_and_sentences_per_corpus(pc, vault):
    units = pc.read_vault(vault)
    rows = pc.census(units, pc.claims_of(units, pc.config_rules(KEYS)))
    flagged = {k: (r['units'], r['units_flagged']) for k, r in rows.items()}
    assert flagged == {'archive': (4, 2), 'session_log': (1, 1), 'index': (3, 1),
                       'topic': (1, 1), 'mint': (1, 1), 'position': (1, 1)}
    # Entry 1's bold title is a question about the server; a title is the
    # prompt, not a claim, so only the local-only sentence counts.
    assert rows['archive']['sentences_by_class']['runtime'] == 1   # the continuation line
    assert rows['archive']['sentences_by_class']['vcs'] == 1
    # Entry 4 is a title cut at its first line break: all prompt, no summary.
    assert rows['archive']['sentences_by_class']['deploy'] == 0
    # The watermark comment and the fenced block are not prose.
    assert rows['session_log']['sentences_by_class']['runtime'] == 0
    assert rows['topic']['sentences_by_class'] == {
        'config': 0, 'vcs': 0, 'runtime': 0, 'install': 1, 'account': 0, 'deploy': 0}
    # A mint's description repeats its body: counted once.
    assert rows['mint']['sentences_flagged'] == 1
    # A position's claim lives in its frontmatter; expires_when is a condition.
    assert rows['position']['sentences_by_class']['deploy'] == 1
    assert rows['position']['sentences_by_class']['runtime'] == 0


def test_the_index_listing_names_the_line(pc, vault):
    units = pc.read_vault(vault)
    listing = pc.index_listing(pc.claims_of(units, ()))
    assert [(r['line'], r['classes']) for r in listing] == [(3, ['vcs'])]
    assert 'def5678' in listing[0]['text']


# ── the sample ──────────────────────────────────────────────────────────────

def _big_vault(tmp_path, n=60):
    d = tmp_path / 'big'
    d.mkdir()
    lines = ['## Archived Session Log']
    for i in range(n):
        lines.append(f'- [2026-02-01] **Task {i}** — Widget {i} was rebuilt from scratch. '
                     f'Commit abc{i:04d}f is local only. The vault is locked for run {i}. '
                     f'Build {i} is stuck in App Store review.')
    (d / 'MEMORY_ARCHIVE.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return d


def test_the_same_seed_draws_the_same_sheet(pc, tmp_path):
    claims = pc.claims_of(pc.read_vault(_big_vault(tmp_path)), ())
    a = pc.draw_sheet(claims, 20, seed=7, unflagged_n=10)
    b = pc.draw_sheet(claims, 20, seed=7, unflagged_n=10)
    c = pc.draw_sheet(claims, 20, seed=8, unflagged_n=10)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert [r['id'] for r in a['claims']] != [r['id'] for r in c['claims']]
    assert len(a['claims']) == 20 and len(a['unflagged']) == 10
    assert all(r['grade'] is None for r in a['claims'] + a['unflagged'])
    assert len({r['id'] for r in a['claims']}) == 20


def test_the_sample_draws_every_class_and_skips_repeats(pc, tmp_path):
    d = _big_vault(tmp_path)
    arch = d / 'MEMORY_ARCHIVE.md'
    # One runtime claim, repeated: a class with one distinct claim gives one.
    arch.write_text(arch.read_text(encoding='utf-8')
                    + '- [2026-02-02] **A** — The server needs a restart today.\n'
                    + '- [2026-02-02] **B** — The server needs a restart today.\n', encoding='utf-8')
    sheet = pc.draw_sheet(pc.claims_of(pc.read_vault(d), ()), 20, seed=1)
    assert sheet['meta']['population'] == {'config': 0, 'vcs': 60, 'runtime': 1, 'install': 0,
                                           'account': 60, 'deploy': 60}
    assert sheet['meta']['allocation']['runtime'] == 1
    assert sum(sheet['meta']['allocation'].values()) == 20
    assert min(sheet['meta']['allocation'][k] for k in ('vcs', 'account', 'deploy')) >= 5


def test_a_new_round_excludes_what_was_already_graded(pc, tmp_path):
    claims = pc.claims_of(pc.read_vault(_big_vault(tmp_path)), ())
    first = pc.draw_sheet(claims, 20, seed=7, unflagged_n=10)
    sheet_path = tmp_path / 'round1.json'
    sheet_path.write_text(json.dumps(first), encoding='utf-8')
    second = pc.draw_sheet(claims, 20, seed=7, unflagged_n=10,
                           excluded=pc.excluded_keys([sheet_path]))
    seen = {r['sentence'] for r in first['claims'] + first['unflagged']}
    assert not seen & {r['sentence'] for r in second['claims'] + second['unflagged']}
    assert second['meta']['excluded_sentences'] == 30


def test_a_sentence_cut_differently_still_counts_as_graded(pc, tmp_path):
    # An earlier sheet graded two pieces. A later splitter keeps the first as
    # part of a longer sentence and cuts the second shorter: both were graded.
    earlier = tmp_path / 'earlier.json'
    earlier.write_text(json.dumps({'claims': [
        {'sentence': 'Commit abc0001f is local only.'},
        {'sentence': 'The vault is locked for run 2. Build 2 is stuck in App Store review.'}]}),
        encoding='utf-8')
    d = tmp_path / 'v'
    d.mkdir()
    (d / 'MEMORY_ARCHIVE.md').write_text(
        '- [2026-02-01] **T** — The widget is rebuilt; Commit abc0001f is local only. and more; '
        'Build 2 is stuck in App Store review.; Commit abc0003f is local only.\n', encoding='utf-8')
    claims = pc.claims_of(pc.read_vault(d), ())
    assert sum(1 for c in claims if c.cls) == 3
    sheet = pc.draw_sheet(claims, 10, seed=1, floor=0, excluded=pc.excluded_keys([earlier]))
    assert [r['sentence'] for r in sheet['claims']] == ['Commit abc0003f is local only.']


def test_the_tool_holds_no_rule_of_its_own(pc):
    from mc import memory_claims
    assert pc.classify is memory_claims.classify
    assert pc.split_sentences is memory_claims.split_sentences
    source = (PROJECT_ROOT / 'mc' / 'memory_claims.py').read_text(encoding='utf-8')
    assert pc.lexicon_hash() == hashlib.sha256(source.encode('utf-8')).hexdigest()[:16]
    assert 'Rule(' not in (EVAL_DIR / 'provenance_census.py').read_text(encoding='utf-8')


# ── scoring ─────────────────────────────────────────────────────────────────

def _sheet(grades, unflagged=()):
    """grades: (class, corpus, grade) per flagged row."""
    return {'meta': {'lexicon': 'x', 'seed': 1,
                     'population': {'vcs': 900, 'config': 100}},
            'claims': [{'id': str(i), 'class': c, 'corpus': k, 'grade': g}
                       for i, (c, k, g) in enumerate(grades)],
            'unflagged': [{'id': f'u{i}', 'grade': g} for i, g in enumerate(unflagged)]}


def test_the_scoring_arithmetic(pc):
    grades = ([('vcs', 'archive', 'correct')] * 8 + [('vcs', 'archive', 'incorrect')] * 2
              + [('config', 'topic', 'correct')] * 5 + [('config', 'topic', 'incorrect')] * 5)
    s = pc.score_sheet(_sheet(grades, ['durable'] * 27 + ['volatile'] * 3))
    assert (s['correct'], s['total']) == (13, 20)
    assert s['precision'] == pytest.approx(0.65)
    assert s['passes'] is False
    assert s['by_class']['vcs'] == {'correct': 8, 'total': 10, 'precision': pytest.approx(0.8)}
    assert s['by_class']['config']['precision'] == pytest.approx(0.5)
    assert s['by_corpus']['topic']['total'] == 10
    # 0.8 on 900 claims and 0.5 on 100: the vault-wide estimate is 0.77.
    assert s['weighted_precision'] == pytest.approx(0.77)
    assert s['unflagged'] == {'missed_volatile': 3, 'total': 30}


def test_the_gate_is_inclusive_at_the_threshold(pc):
    at = _sheet([('vcs', 'archive', 'c')] * 45 + [('vcs', 'archive', 'i')] * 5)
    under = _sheet([('vcs', 'archive', 'c')] * 44 + [('vcs', 'archive', 'i')] * 6)
    assert pc.score_sheet(at)['precision'] == pytest.approx(0.9)
    assert pc.score_sheet(at)['passes'] is True
    assert pc.score_sheet(under)['passes'] is False


def test_an_unfinished_sheet_has_no_precision(pc):
    with pytest.raises(pc.SheetNotGraded) as e:
        pc.score_sheet(_sheet([('vcs', 'archive', 'correct'), ('vcs', 'archive', None),
                               ('vcs', 'archive', 'maybe')]))
    assert '2 of 3' in str(e.value)
    with pytest.raises(pc.SheetNotGraded):
        pc.score_sheet(_sheet([('vcs', 'archive', 'correct')], [None]))


# ── read-only ───────────────────────────────────────────────────────────────

def test_a_run_leaves_the_memory_directory_byte_identical(pc, vault, tmp_path, capsys):
    before = _fingerprint(vault)
    out = tmp_path / 'out'
    sheet = out / 'sheet.json'
    assert pc.main(['--memory-dir', str(vault), '--out', str(out / 'census.json')]) == 0
    assert pc.main(['--memory-dir', str(vault), '--index', '--no-write']) == 0
    assert pc.main(['--memory-dir', str(vault), '--sample', '5', '--seed', '3',
                    '--unflagged', '3', '--sheet', str(sheet)]) == 0
    filled = json.loads(sheet.read_text(encoding='utf-8'))
    for row in filled['claims']:
        row['grade'] = 'correct'
    for row in filled['unflagged']:
        row['grade'] = 'durable'
    sheet.write_text(json.dumps(filled), encoding='utf-8')
    assert pc.main(['--score', str(sheet)]) == 0
    printed = capsys.readouterr().out
    assert 'PASS' in printed and 'flagged volatile' in printed
    assert _fingerprint(vault) == before
    assert json.loads((out / 'census.json').read_text(encoding='utf-8'))['index_bullets'] == 3


def test_an_output_path_inside_the_memory_directory_is_refused(pc, vault):
    before = _fingerprint(vault)
    with pytest.raises(SystemExit) as e:
        pc.main(['--memory-dir', str(vault), '--out', str(vault / 'census.json')])
    assert 'read-only' in str(e.value)
    with pytest.raises(SystemExit):
        pc.main(['--memory-dir', str(vault), '--sample', '2', '--seed', '1',
                 '--sheet', str(vault / 'sub' / 'sheet.json')])
    assert _fingerprint(vault) == before
