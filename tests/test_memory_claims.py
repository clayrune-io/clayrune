"""MC-916 U1: the memory claim classifier, `mc/memory_claims.py`.

The module splits a memory unit into sentences and files each as durable or
as a volatile claim with a class (docs/MEMORY_PROVENANCE_SPEC.md section 4).
It has no caller yet; `tools/memory-eval/provenance_census.py` imports it to
measure its precision.

What these tests pin:
  * the recorded bug: a case-insensitive `ON\\b` matched the word "on" and
    flagged 67% of the archive (spec 1.3);
  * event versus state (spec 4.2) and the durable kinds of spec 4.3;
  * each guard added after the U0 grading rounds, by the guard's own name, so
    a sentence that stays durable for some other reason does not pass for it;
  * the terse state tags a curated index uses, and where they stop;
  * the module is pure: it imports nothing but `re` and `typing`.

Every sentence here is invented. No real memory is read.
"""
import ast
import re
from pathlib import Path

import pytest

from mc import memory_claims as mc_claims

PROJECT_ROOT = Path(__file__).parent.parent
KEYS = ['scribe_checkpoint_enabled', 'condense_mode', 'read_floor_topk', 'port']
KEY_RULES = mc_claims.config_rules(KEYS)


def _classes(sentence):
    return sorted({h.cls for h in mc_claims.classify(sentence, KEY_RULES)})


def _guards(sentence):
    """Guard names that discounted a match in the sentence."""
    return sorted({g for _, g in mc_claims.trace(sentence, KEY_RULES) if g})


# ── the recorded bug ────────────────────────────────────────────────────────

ON_IN_PROSE = [
    'Worked on the settings page and shipped it on master.',
    'Committed abc1234 on branch feature/x and moved on to the next item.',
    'The toggle is on the settings page, under Agent.',
    'The scribe_checkpoint_enabled key is on the editable list.',
    'Turned the light off the main path and carried on with the review.',
    'The notes DEPEND ON the widget cache being rebuilt first.',
]


@pytest.mark.parametrize('sentence', ON_IN_PROSE)
def test_the_word_on_in_prose_is_not_a_state(sentence):
    # The first census's pattern does match these: the fixture is the bug.
    assert re.search(r'\b(?:ON|OFF)\b', sentence, re.I)
    assert mc_claims.classify(sentence, KEY_RULES) == []
    assert mc_claims.trace(sentence, KEY_RULES) == []      # no rule matched at all


def test_on_as_a_value_still_counts():
    assert _classes('scribe_checkpoint_enabled is on.') == ['config']
    assert _classes('Shipped behind scribe_checkpoint_enabled (ON).') == ['config']
    assert _classes('The flag is OFF by default.') == ['config']


# ── event versus state (spec 4.2), and what stays durable (spec 4.3) ────────

EVENT_STATE_PAIRS = [
    ('Committed abc1234 on branch feature/x.', 'abc1234 is local only.', 'vcs'),
    ('Merged abc1234 into master and pushed.', 'Commit abc1234 is merged but not pushed.', 'vcs'),
    ('Restarted the server after the fix.', 'The server needs a restart to load the fix.', 'runtime'),
    ('Installed the widget CLI during setup.', 'The widget CLI is not installed.', 'install'),
    ('Published the release notes for v2.4.6.', 'v2.4.6 is the latest release.', 'deploy'),
    ('Rotated the deploy token on Tuesday.', 'The deploy token is expired.', 'account'),
    ('Turned the widget digest off in the settings file.', 'condense_mode=structured in the live config.',
     'config'),
]


@pytest.mark.parametrize('event,state,cls', EVENT_STATE_PAIRS)
def test_an_event_is_durable_and_a_state_is_volatile(event, state, cls):
    assert mc_claims.classify(event, KEY_RULES) == []
    assert _classes(state) == [cls]


DURABLE = [
    'Fixed in abc1234 and shipped in v2.4.6.',                     # events with an object
    'We chose the orange widget because Ron saw both and picked it.',  # a decision and its reason
    'Ron prefers short replies on the phone.',                     # a preference
    'The p95 was 1.53 s on 2026-01-04, measured over 50 opens.',   # a dated number
    'When the vault is locked the route returns 423.',             # how code works
    'If the server is down the poller backs off.',                 # a condition
    'Is the server running old code?',                             # a question
    'The server was running old code, so the fix did not take.',   # history
    'The branch must not be pushed before review.',                # an instruction
    'He wrote "the vault is locked" in the ticket.',               # somebody's words
]


@pytest.mark.parametrize('sentence', DURABLE)
def test_a_durable_statement_is_not_flagged(sentence):
    assert mc_claims.classify(sentence, KEY_RULES) == []


CLASS_EXAMPLES = {
    'config': ['read_floor_topk is set to 6.', 'The feature is default-on.'],
    'vcs': ['Branch feature/x is 3 commits ahead of master.', 'The fix sits on its own branch.',
            'The branch has unpushed work.'],
    'runtime': ['The server is still running old code.', 'The tunnel daemon is down.',
                'PID 4512 holds the lock.'],
    'install': ['The codex CLI is now on 0.158.0.', 'Playwright is missing.'],
    'account': ['The vault is locked.', 'The weekly limit is reached.',
                'The browser profile is still signed in.'],
    'deploy': ['The build is stuck in App Store review.', 'The site still shows old pricing.',
               'The new installer is not yet released.'],
}


@pytest.mark.parametrize('cls', sorted(CLASS_EXAMPLES))
def test_every_class_flags_its_examples(cls):
    for sentence in CLASS_EXAMPLES[cls]:
        assert cls in _classes(sentence), sentence


def test_a_one_word_key_is_not_a_config_anchor():
    assert mc_claims.classify('The port=5199 default is kept for old installs.', KEY_RULES) == []
    assert mc_claims.classify('condense_mode is the setting that picks the writer.', KEY_RULES) == []
    # No registry passed in: a named key is just a word.
    assert mc_claims.classify('condense_mode=structured in the live config.') == []


# ── one test per fix from the U0 grading rounds ─────────────────────────────

def test_a_why_clause_is_a_cause_and_stays_durable():
    # Spec 4.3 files causes as durable. The mechanism is worded in the present tense.
    unit = ('Mail went out the slow way and nothing was lost. '
            '_why:_ A cold start of the widget box leaves the vault locked; check it first.')
    sentences = mc_claims.split_sentences(unit)
    assert sentences == [
        'Mail went out the slow way and nothing was lost.',
        '_why:_ A cold start of the widget box leaves the vault locked; check it first.']
    assert _guards(sentences[1]) == ['cause']
    assert mc_claims.classify(sentences[1], KEY_RULES) == []
    # The same words outside a why clause are a claim.
    assert _classes('The run stopped early, the vault locked.') == ['account']


def test_single_quoted_words_are_not_this_notes_claim():
    refuted = "Older entries claiming 'default-OFF / widget index stale' were a misread and were removed."
    assert _guards(refuted) == ['quoted']
    assert mc_claims.classify(refuted, KEY_RULES) == []
    # An apostrophe opens no quote.
    assert _classes("The widget CLI isn't installed and the build box's vault is locked.") == [
        'account', 'install']


def test_a_condition_governs_its_whole_clause():
    far = ('Begins when the widget-colour branch (the orange one) and the long-awaited '
           'widget cache groundwork commits are merged.')
    assert far.index('are merged') - far.index('when') > 60       # past the hedge window
    assert _guards(far) == ['condition']
    assert mc_claims.classify(far, KEY_RULES) == []
    # A comma ends the clause the condition governs.
    closed = ('When the review of the widget-colour groundwork finally came back from the night shift, '
              'the branch is merged.')
    assert _classes(closed) == ['vcs']


def test_an_example_inside_a_rule_is_not_a_claim():
    unit = 'The widget builder needs a stated reason (e.g. Codex allowance exhausted, or a Claude-only step).'
    assert mc_claims.split_sentences(unit) == [unit]              # "e.g. Codex" ends no sentence
    assert _guards(unit) == ['example']
    assert mc_claims.classify(unit, KEY_RULES) == []
    # The stop of "e.g." opens no clause of its own, even straight before the match.
    assert _guards('The widget builder needs a stated reason (e.g. vault locked, or a Claude-only step).') == [
        'example']
    # Closing the bracket closes the example.
    assert _classes('Checked the widget list (e.g. the cache). Codex allowance exhausted.') == ['account']


def test_a_wanted_state_is_not_the_state():
    lesson = 'The widget filter shipped opt-in and went unused (lesson: need default-on).'
    assert _guards(lesson) == ['wanted']
    assert mc_claims.classify(lesson, KEY_RULES) == []
    # "needs the vault unlocked" does say the vault is locked.
    assert _classes('Publishing still needs the vault unlocked.') == ['account']


@pytest.mark.parametrize('sentence', [
    'Widget fix (commit abc1234, unpushed at the time) carried the new prices.',
    'The vault locked earlier forced the mail onto the slow path.',
])
def test_a_past_marker_after_the_match_makes_it_history(sentence):
    assert _guards(sentence) == ['past']
    assert mc_claims.classify(sentence, KEY_RULES) == []


def test_live_at_a_hard_line_wrap_is_read_with_its_noun():
    wrapped = ('The widget ledger carries a counter and a short digest, one row per LIVE\n'
               'worker, and the row is removed when that worker ends.')
    sentences = mc_claims.split_sentences(wrapped)
    assert len(sentences) == 1 and 'per LIVE worker' in sentences[0]
    assert mc_claims.classify(sentences[0], KEY_RULES) == []
    # Cut at the line break the tag looked clause-final: that was the bug.
    assert _classes(wrapped.split('\n')[0]) == ['deploy']
    # Short lines, a full stop, or a capital on the next line: separate lines.
    assert mc_claims.split_sentences('Widget backend LIVE\nsince the last release train') == [
        'Widget backend LIVE', 'since the last release train']
    assert len(mc_claims.split_sentences(
        'The widget cache is rebuilt from scratch on every single start.\nthe tunnel daemon is down')) == 2


# ── terse state tags: how a curated index writes state ──────────────────────

TERSE_TAGS = [
    ('Idle sweep ships with the widget trim (ON, 30min).', 'config'),
    ('Widget timing probe: on by default.', 'config'),
    ('Mode B is the default runtime.', 'config'),
    ('Balanced is the default.', 'config'),
    ('The widget digest is OFF.', 'config'),
    ('Widget router: three-way pick at dispatch, merged + live.', 'deploy'),
    ('Widget note-taker for long sessions (live).', 'deploy'),
    ('Widget backend LIVE (abc1234).', 'deploy'),
    ('The widget page is not live.', 'deploy'),
    ('The widget probe is live locally at the test page.', 'deploy'),
]


@pytest.mark.parametrize('sentence,cls', TERSE_TAGS)
def test_a_terse_state_tag_is_flagged(sentence, cls):
    assert _classes(sentence) == [cls]


NOT_TERSE_TAGS = [
    'Items 1 and 2 shipped & live 2026-06-03.',                  # dated: an event
    'The widget went LIVE on Tuesday.',                          # an event
    "Never prune a LIVE session's marker.",                      # names a thing
    'The stale copy is a drift trap, not live bug.',             # names a thing
    'Rebuilt the widget cache _(live)_ and moved on to the docs.',   # an entry's status marker
    'Widget storage: one box + disk (live) + cold archive.',     # "(live)" as an adjective
    'The night shift is the default reviewer for widget work.',  # a convention, not a setting
]


@pytest.mark.parametrize('sentence', NOT_TERSE_TAGS)
def test_an_event_or_a_named_thing_is_not_a_terse_tag(sentence):
    assert mc_claims.classify(sentence, KEY_RULES) == []


def test_a_bare_tag_is_read_with_the_sentence_before_it():
    text = "The widget digest rewrote every finished reply. OFF; don't turn it back on."
    sentences = mc_claims.split_sentences(text)
    assert sentences[0] == 'The widget digest rewrote every finished reply. OFF'
    assert _classes(sentences[0]) == ['config']
    # The tag opens its own clause: a condition before the full stop does not reach it.
    assert _classes('Check when the widget digest rewrote a reply. OFF') == ['config']
    # No sentence before it that was kept: the tag is dropped, not moved.
    assert mc_claims.split_sentences('Too short. OFF; and then the widget cache was rebuilt.') == [
        'and then the widget cache was rebuilt.']


# ── a unit ──────────────────────────────────────────────────────────────────

def test_a_unit_is_split_and_each_sentence_filed():
    unit = ('Rebuilt the widget cache and merged abc1234 into master. Commit abc1234 is local only. '
            'The server needs a restart to load it.\n'
            '```\nthe server is down inside a code fence\n```\n'
            '<!-- the vault is locked inside a comment -->')
    got = mc_claims.claims(unit, KEY_RULES)
    assert [(c.sentence, c.volatile, c.cls) for c in got] == [
        ('Rebuilt the widget cache and merged abc1234 into master.', False, None),
        ('Commit abc1234 is local only.', True, 'vcs'),
        ('The server needs a restart to load it.', True, 'runtime'),
    ]
    assert [h.rule for h in got[1].hits] == ['local_only']
    assert got[0].hits == ()


def test_a_sentence_in_two_classes_is_filed_under_the_first():
    both = mc_claims.claims('The server is down and abc1234 is local only.', KEY_RULES)[0]
    assert {h.cls for h in both.hits} == {'vcs', 'runtime'}
    assert both.cls == 'vcs'                                   # CLASSES order


def test_every_rule_has_a_known_class_and_a_name_of_its_own():
    rules = list(mc_claims._RULES) + KEY_RULES
    assert {r.cls for r in rules} <= set(mc_claims.CLASSES)
    names = [f'{r.cls}.{r.name}' for r in rules]
    assert len(names) == len(set(names))


# ── purity ──────────────────────────────────────────────────────────────────

def test_the_module_is_pure():
    tree = ast.parse((PROJECT_ROOT / 'mc' / 'memory_claims.py').read_text(encoding='utf-8'))
    imported = set()
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert imported == {'re', 'typing'}
    assert not called & {'open', 'print', 'eval', 'exec', '__import__'}
