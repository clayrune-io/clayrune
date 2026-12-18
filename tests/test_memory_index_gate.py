"""MC-892 U2: the per-line delivery gate, as a report that moves nothing.

`mc/memory_index_gate.py` holds the rules; `tools/memory-eval/index_gate.py`
collects real messages, replays them through the production search and
writes a verdict file. Before this unit nothing asked, per line, whether
anything else would deliver what the line says.

The test that matters most is the F1 fixture. On 2026-09-01 67 index lines
were copied into the archive; the copy existed, each line retrieved itself at
rank 1, and the lines were delivered on 0 of 160 real tasks. The fixture
rebuilds that with the REAL search: a twin that is found by the line's own
text and never by the messages that need it. The gate must say STAY.
"""
import hashlib
import importlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
EVAL_DIR = PROJECT_ROOT / 'tools' / 'memory-eval'

import mc.memory_index_gate as gate  # noqa: E402

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
P = {'id': 'p1'}


def _iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat()


def _ev(**over):
    kw = dict(now=NOW, n_messages=5000, counters_since=_iso(100),
              sections=['Architecture'])
    kw.update(over)
    return gate.Evidence(**kw)


def _facts(**over):
    kw = dict(heading='Architecture', carriers={'arch_x.md'}, need_strict=8,
              hit_strict=8, need_loose=12, hit_loose=11, last_delivery=_iso(2))
    kw.update(over)
    return gate.LineFacts(**kw)


# ── the pass rule ───────────────────────────────────────────────────────────

def test_a_line_passes_only_when_every_rule_holds():
    assert gate.judge(_facts(), _ev()) == (gate.PASS, [])


@pytest.mark.parametrize('facts, why', [
    (dict(carriers=set()), gate.NO_CARRIER),
    (dict(need_strict=4, hit_strict=4), gate.FEW_NEED_EVENTS),
    (dict(need_strict=0, hit_strict=0, need_loose=10, hit_loose=10), gate.FEW_NEED_EVENTS),
    (dict(need_strict=10, hit_strict=7), gate.UNDELIVERED_STRICT),
    (dict(need_strict=8, hit_strict=8, need_loose=20, hit_loose=15), gate.UNDELIVERED_LOOSE),
    (dict(last_delivery=_iso(31)), gate.NO_RECENT_DELIVERY),
    (dict(last_delivery=None), gate.NO_RECENT_DELIVERY),
    (dict(last_delivery='not a time'), gate.NO_RECENT_DELIVERY),
    (dict(heading='Decisions in force'), gate.SECTION_NOT_LISTED),
])
def test_each_rule_alone_keeps_the_line(facts, why):
    verdict, reasons = gate.judge(_facts(**facts), _ev())
    assert verdict == gate.STAY and reasons == [why]


def test_zero_deliveries_fails_under_both_cut_offs():
    """F1's number: delivered on 0 of 160. 0% is under 80%, twice."""
    never = _facts(need_strict=8, hit_strict=0, need_loose=12, hit_loose=0)
    assert gate.judge(never, _ev()) == (
        gate.STAY, [gate.UNDELIVERED_STRICT, gate.UNDELIVERED_LOOSE])


def test_both_cut_offs_are_at_80_percent_and_both_are_required():
    assert gate.PASS_RATE == (4, 5)
    assert gate.STRICT_SHARED == 3 and gate.LOOSE_SHARED == 2
    assert gate.MIN_NEED_EVENTS == 5
    exactly = _facts(need_strict=5, hit_strict=4, need_loose=10, hit_loose=8)
    assert gate.judge(exactly, _ev())[0] == gate.PASS
    just_under = _facts(need_strict=9, hit_strict=7, need_loose=10, hit_loose=8)
    assert gate.judge(just_under, _ev()) == (gate.STAY, [gate.UNDELIVERED_STRICT])
    # 14 lines passed one cut-off on 2026-12-18 and only 2 passed both.
    loose_only = _facts(need_strict=1, hit_strict=0, need_loose=15, hit_loose=12)
    assert gate.judge(loose_only, _ev())[0] == gate.STAY
    assert gate.passes_cutoff(loose_only, strict=False)
    assert not gate.passes_cutoff(loose_only, strict=True)


# ── missing evidence fails closed (plan 3.3) ────────────────────────────────

@pytest.mark.parametrize('ev, why', [
    (dict(counters_since=None), gate.COUNTERS_MISSING),
    (dict(counters_error='delivery_stats.json unreadable (JSONDecodeError)'),
     gate.COUNTERS_MISSING),
    (dict(counters_since='garbage'), gate.COUNTERS_MISSING),
    (dict(counters_since=_iso(29)), gate.COUNTERS_YOUNG),
    (dict(n_messages=999), gate.FEW_MESSAGES),
    (dict(replay_error='KeyError: tf'), gate.REPLAY_FAILED),
    (dict(sections=None), gate.NO_SECTION_LIST),
    (dict(sections=[]), gate.NO_SECTION_LIST),
])
def test_missing_evidence_keeps_a_line_that_would_otherwise_pass(ev, why):
    verdict, reasons = gate.judge(_facts(), _ev(**ev))
    assert verdict == gate.STAY and reasons == [why]


def test_feedback_and_gotchas_stay_even_when_the_operator_lists_them():
    listed = ['Working with me — feedback the user has given',
              'Gotchas that cost hours (bug classes, not one-off fixes)', 'Architecture']
    for heading in listed[:2]:
        verdict, reasons = gate.judge(_facts(heading=heading), _ev(sections=listed))
        assert verdict == gate.STAY and reasons == [gate.SECTION_RESIDENT], heading
    assert gate.judge(_facts(), _ev(sections=listed))[0] == gate.PASS


def test_a_section_is_matched_by_its_whole_heading():
    ev = _ev(sections=['## architecture  — read before touching a subsystem'])
    ok = _facts(heading='Architecture — read before touching a subsystem')
    assert gate.judge(ok, ev)[0] == gate.PASS
    assert gate.judge(_facts(heading='Architecture'), ev)[1] == [gate.SECTION_NOT_LISTED]


# ── carriers, need events, real messages ────────────────────────────────────

def _unit(file, text, cls='topic', uid=None):
    toks = gate.default_tokens(text)
    return {'file': file, 'text': text, 'cls': cls, 'uid': uid or file,
            'tf': {t: toks.count(t) for t in toks}}


LINE = '- [2026-03-01] zebrafrob quuxmarm thrwibble kelpiedaemon frobsetting moved'


def _carriers(units, line=LINE):
    lines = gate.parse_lines('## Architecture\n' + line)
    df = gate.document_frequency(units)
    toks = [gate.distinctive(gate.default_tokens(gate.visible_text(ln.text)), df, len(units))
            for ln in lines]
    return gate.find_carriers(lines, toks, units)[0]


def test_a_twin_and_a_linked_note_are_carriers():
    twin = _unit('MEMORY_ARCHIVE.md', '- [2026-03-01] **zebrafrob** quuxmarm thrwibble '
                 'kelpiedaemon note', 'archive', 'MEMORY_ARCHIVE.md#aa')
    far = _unit('other.md', 'zebrafrob and nothing else in common')
    assert _carriers([twin, far]) == {'MEMORY_ARCHIVE.md#aa'}
    linked = _unit('arch_kelpie.md', 'unrelated words entirely')
    got = _carriers([linked], '- [Kelpie](arch_kelpie.md) — zebrafrob quuxmarm thrwibble')
    assert got == {'arch_kelpie.md'}
    assert _carriers([linked], '- see [[arch-kelpie]] for zebrafrob') == {'arch_kelpie.md'}


def test_a_moved_copy_is_never_a_carrier():
    """The copy of a line is what was checked on 2026-09-01. It proves the line
    was written somewhere, not that anything is delivered."""
    copy_in_archive = _unit('MEMORY_ARCHIVE.md', LINE.replace('[2026-03-01]', '[2026-03-01 auto]'),
                            'archive', 'MEMORY_ARCHIVE.md#bb')
    in_fold_file = _unit('index_folded_lines.md', '## Folded 2026-12-18\n' + LINE + ' and more')
    in_project_fold = _unit('proj_index_folded_lines.md', LINE + ' zebrafrob quuxmarm')
    assert _carriers([copy_in_archive, in_fold_file, in_project_fold]) == set()
    pointer = '- [Folded index lines](index_folded_lines.md) — zebrafrob quuxmarm thrwibble'
    assert _carriers([in_fold_file], pointer) == set(), 'a link to the fold file counted'


def test_a_managed_entry_is_not_a_carrier():
    managed = _unit('SESSION_LOG.md#managed', 'zebrafrob quuxmarm thrwibble kelpiedaemon '
                    'frobsetting moved yesterday', 'managed', 'SESSION_LOG.md#managed#cc')
    assert _carriers([managed]) == set()


def test_a_line_with_under_three_distinctive_tokens_has_no_twin():
    twin = _unit('MEMORY_ARCHIVE.md', '- [2026-03-01] zebrafrob quuxmarm', 'archive', 'A#1')
    assert _carriers([twin], '- zebrafrob quuxmarm') == set()


def test_the_lines_own_text_is_never_a_query():
    lines = gate.parse_lines('## Architecture\n' + LINE)
    toks = [set(gate.default_tokens(LINE)) - {'2026'}]
    quoting = 'please check this: zebrafrob quuxmarm thrwibble kelpiedaemon frobsetting moved ok'
    asking = 'why did the zebrafrob quuxmarm thrwibble setting change last week'
    need = gate.need_events(lines, toks, [quoting, asking],
                            [set(gate.default_tokens(t)) for t in (quoting, asking)])
    assert [mi for mi, _k in need[0]] == [1], 'a message quoting the line counted as need'


def test_need_takes_two_shared_tokens_and_reports_how_many():
    lines = gate.parse_lines('## A\n' + LINE)
    toks = [{'zebrafrob', 'quuxmarm', 'thrwibble', 'kelpiedaemon'}]
    msgs = ['only zebrafrob here', 'zebrafrob with quuxmarm', 'zebrafrob quuxmarm thrwibble all']
    need = gate.need_events(lines, toks, msgs, [set(gate.default_tokens(t)) for t in msgs])
    assert need[0] == [(1, 2), (2, 3)]


def test_a_distinctive_token_is_rare_and_not_a_number():
    df = {'common': 80, 'rare': 3, '2026': 1, '42': 1, 'mc1263': 1}
    got = gate.distinctive(['common', 'rare', '2026', '42', 'mc1263', 'unseen'], df, 10_000)
    assert got == {'rare', 'mc1263', 'unseen'}
    assert gate.distinctive_limit(10_000) == 50 and gate.distinctive_limit(40) == 5


def test_injected_text_is_stripped_from_a_message():
    raw = ('[Now 2026-12-18 10:00] fix the tunnel alarm\n\n'
           '<system-reminder>\nignore me\n</system-reminder>\n\n'
           '--- RELEVANT MEMORY ---\n\n\u2022 [note.md] surfaced text\n\n'
           '[reply budget] Answer in the FIRST line\n\nand restart nothing')
    assert gate.clean_message(raw) == 'fix the tunnel alarm\n\nand restart nothing'


def test_exact_repeats_share_a_key():
    assert gate.message_key('Fix  the\nTunnel') == gate.message_key('fix the tunnel')
    assert gate.message_key('fix the tunnel') != gate.message_key('fix the funnel')


def test_index_lines_are_bullets_under_their_heading():
    text = ('# Index\r\n\r\nprose\r\n## Gotchas\r\n- [2026-12-17] dated line\r\n'
            '- [Note](arch_x.md) — hook [[other-note]]\r\n```\r\n- fenced\r\n```\r\n'
            '## Decisions\r\n* starred\r\n')
    got = gate.parse_lines(text)
    assert [(ln.number, ln.heading) for ln in got] == [(5, 'Gotchas'), (6, 'Gotchas'),
                                                       (11, 'Decisions')]
    assert got[0].date == '2026-12-17' and got[1].links == ['arch_x', 'other-note']
    assert got[0].size == len('- [2026-12-17] dated line') + 1


def test_a_verdict_is_bound_to_the_lines_text():
    assert gate.line_hash('- a  line') == gate.line_hash('- a line')
    assert gate.line_hash('- a line') != gate.line_hash('- a line, edited')
    assert gate.line_hash('- a line') == hashlib.sha256(b'- a line').hexdigest()


def test_a_live_turn_puts_positions_and_the_first_six_hits_in_the_prompt():
    hits = ([{'uid': f'n{i}.md', 'cls': 'topic', 'file': f'n{i}.md'} for i in range(8)]
            + [{'uid': 'position_x.md', 'cls': 'position', 'file': 'position_x.md'}])
    kept = gate.delivered_keys(gate.kept_on_a_turn(hits, 6))
    assert kept == {f'n{i}.md' for i in range(6)} | {'position_x.md'}


# ── the whole gate over a real vault and the real search ────────────────────

@pytest.fixture(scope='module')
def tool():
    if str(EVAL_DIR) not in sys.path:
        sys.path.insert(0, str(EVAL_DIR))
    return importlib.import_module('index_gate')


FILLER = [{'kind': 'dispatch', 'day': '2026-12-01',
           'text': f'filler{i} padding sentence nobody needs number{i}'} for i in range(1000)]
DECOY_WORDS = [[f'decoy{i}{w}' for w in ('alpha', 'beta', 'gamma', 'delta')] for i in range(7)]


def _needing(n=6):
    """Real-message stand-ins that need the line (3 shared tokens) and are
    mostly about seven other things."""
    crowd = ' '.join(w for ws in DECOY_WORDS for w in ws)
    return [{'kind': 'dispatch', 'day': '2026-12-10',
             'text': f'variant{i} zebrafrob quuxmarm thrwibble broke; also {crowd}'}
            for i in range(n)]


@pytest.fixture()
def vault(tmp_path, monkeypatch):
    import server  # noqa: F401
    from mc import memory as mem
    d = tmp_path / 'vault'
    d.mkdir()
    monkeypatch.setattr(mem, '_get_memory_path', lambda p: d / 'MEMORY.md')
    (d / 'MEMORY.md').write_text(
        mem._mem_compose('# Index\n\n## Architecture\n' + LINE + '\n', [], []),
        encoding='utf-8')
    twin = '- [2026-03-01] **zebrafrob** quuxmarm thrwibble kelpiedaemon frobsetting note'
    (d / 'MEMORY_ARCHIVE.md').write_text('# Archive\n\n' + twin + '\n', encoding='utf-8')
    twin_uid = mem._unit_uid('MEMORY_ARCHIVE.md', twin, 'archive')

    def crowd():
        for i, words in enumerate(DECOY_WORDS):
            (d / f'reference_decoy{i}.md').write_text(
                (' '.join(words) + '\n') * 3, encoding='utf-8')

    def run(tool, messages, **over):
        kw = dict(now=NOW, sections=['Architecture'], topk=6, expand=0,
                  counters={'since': _iso(100), 'units': {twin_uid: {'n': 4, 'last': _iso(1)}}})
        kw.update(over)
        return tool.run_gate(mem, P, FILLER + messages, **kw)
    return {'dir': d, 'mem': mem, 'twin_uid': twin_uid, 'crowd': crowd, 'run': run}


def test_f1_a_twin_that_only_retrieves_itself_is_not_delivered(vault, tool):
    """F1. The twin exists, the line's own text finds it at rank 1, and no
    real message that needs the line gets it in its top hits."""
    vault['crowd']()
    mem = vault['mem']
    own = mem._memory_search(P, LINE, 6, expand=0, record=None, keep_internal=True)
    assert own and own[0]['uid'] == vault['twin_uid'], 'fixture: the twin must find itself'
    res = vault['run'](tool, _needing())
    row = res['rows'][0]
    assert row['facts'].carriers == {vault['twin_uid']}, 'an existence check would be green'
    assert (row['facts'].need_strict, row['facts'].hit_strict) == (6, 0)
    assert row['verdict'] == gate.STAY
    assert row['reasons'] == [gate.UNDELIVERED_STRICT, gate.UNDELIVERED_LOOSE]


def test_the_same_line_passes_when_its_twin_is_what_the_messages_get(vault, tool):
    """The control: without the crowd the twin is delivered, so the gate is
    measuring delivery and not refusing everything."""
    res = vault['run'](tool, _needing())
    row = res['rows'][0]
    assert (row['facts'].need_strict, row['facts'].hit_strict) == (6, 6)
    assert row['verdict'] == gate.PASS and row['reasons'] == []


def test_four_need_events_is_not_enough(vault, tool):
    row = vault['run'](tool, _needing(4))['rows'][0]
    assert row['verdict'] == gate.STAY and row['reasons'] == [gate.FEW_NEED_EVENTS]


@pytest.mark.parametrize('over, why', [
    (dict(counters={}, counters_error='delivery_stats.json does not exist'),
     gate.COUNTERS_MISSING),
    (dict(sections=None), gate.NO_SECTION_LIST),
])
def test_missing_counters_or_no_section_list_keeps_a_delivered_line(vault, tool, over, why):
    row = vault['run'](tool, _needing(), **over)['rows'][0]
    assert row['verdict'] == gate.STAY and why in row['reasons']


def test_a_replay_that_raises_keeps_every_line(vault, tool, capsys):
    def broken(_items):
        raise KeyError('tf')
    res = vault['run'](tool, _needing(), search=broken)
    assert res['rows'][0]['verdict'] == gate.STAY
    assert gate.REPLAY_FAILED in res['rows'][0]['reasons']
    assert 'replay failed' in capsys.readouterr().err


def test_under_a_thousand_messages_keeps_every_line(vault, tool):
    res = tool.run_gate(vault['mem'], P, _needing(), now=NOW, sections=['Architecture'],
                        topk=6, expand=0,
                        counters={'since': _iso(100),
                                  'units': {vault['twin_uid']: {'last': _iso(1)}}})
    assert res['rows'][0]['reasons'] == [gate.FEW_MESSAGES]


def test_the_run_changes_no_file_and_the_report_names_no_line_text(vault, tool):
    before = {f.name: f.read_bytes() for f in vault['dir'].iterdir()}
    res = vault['run'](tool, _needing())
    assert {f.name: f.read_bytes() for f in vault['dir'].iterdir()} == before
    text = tool.render(res)
    assert 'reports only' in text and 'zebrafrob' not in text
    assert 'PASS 1 lines' in text
    doc = tool.verdict_file(res, NOW.isoformat())
    assert json.loads(json.dumps(doc)) == doc
    rec = doc['lines'][0]
    assert rec['hash'] == gate.line_hash(LINE) and rec['verdict'] == gate.PASS
    assert 'zebrafrob' not in json.dumps({k: v for k, v in rec.items() if k != 'carriers'})


def test_neither_file_can_remove_move_or_stamp_an_index_line():
    """U2 is a report. The mover, the fold and the stamp live elsewhere and
    neither new file may reach them."""
    for path in (PROJECT_ROOT / 'mc' / 'memory_index_gate.py', EVAL_DIR / 'index_gate.py'):
        src = path.read_text(encoding='utf-8')
        for name in ('demote_line', 'guarded_append', 'fold_file_text', 'stamp(',
                     '_commit_managed_entry', 'condense'):
            assert name not in src, f'{path.name} references {name}'
    rules = (PROJECT_ROOT / 'mc' / 'memory_index_gate.py').read_text(encoding='utf-8')
    for name in ('open(', 'write_text', '_atomic_write_text', 'unlink', 'os.replace',
                 'import os', 'pathlib', 'shutil'):
        assert name not in rules, name


def test_the_counters_file_name_is_the_one_the_server_writes(tool):
    from mc import memory_delivery
    assert tool.STATS_FILE == memory_delivery.STATS_FILE


# ── reading transcripts ─────────────────────────────────────────────────────

def _rec(text, ts='2026-12-10T10:00:00Z', **extra):
    return json.dumps({'type': 'user', 'timestamp': ts,
                       'message': {'role': 'user', 'content': text}, **extra},
                      separators=(',', ':'))


def test_a_transcript_gives_one_dispatch_then_turns(tool, tmp_path):
    f = tmp_path / 's.jsonl'
    f.write_text('\n'.join([
        _rec('<system-reminder>injected</system-reminder>\n\nfix the tunnel quota alarm now'),
        _rec([{'type': 'tool_result', 'content': 'tool output that is long enough'}]),
        _rec('a sidechain message that is long enough', isSidechain=True),
        _rec('ok'),
        _rec([{'type': 'text', 'text': 'now restart the supervisor and check the log'}]),
        _rec('an old message from a resumed session', ts='2026-08-01T00:00:00Z'),
        'not json "role":"user"',
    ]) + '\n', encoding='utf-8')
    got = tool.read_transcript(str(f), '2026-09-19')
    assert got == [('dispatch', '2026-12-10', 'fix the tunnel quota alarm now'),
                   ('turn', '2026-12-10', 'now restart the supervisor and check the log')]


def test_exact_repeats_across_transcripts_are_one_message(tool, tmp_path):
    for name in ('a.jsonl', 'b.jsonl'):
        (tmp_path / name).write_text(_rec('the same dispatched brief sent twice') + '\n',
                                     encoding='utf-8')
    got = tool.collect_messages([str(tmp_path / 'a.jsonl'), str(tmp_path / 'b.jsonl')],
                                '2026-09-19')
    assert [m['text'] for m in got] == ['the same dispatched brief sent twice']


def test_an_unreadable_transcript_is_skipped_out_loud(tool, tmp_path, capsys):
    assert tool.read_transcript(str(tmp_path / 'gone.jsonl'), '2026-09-19') == []
    assert 'transcript skipped' in capsys.readouterr().err


def test_unreadable_counters_are_an_error_not_an_empty_file(tool, tmp_path, capsys):
    assert tool.read_counters(tmp_path)[1].endswith('does not exist')
    (tmp_path / tool.STATS_FILE).write_text('{not json', encoding='utf-8')
    data, err = tool.read_counters(tmp_path)
    assert data == {} and 'unreadable' in err
    assert 'unreadable' in capsys.readouterr().err
    (tmp_path / tool.STATS_FILE).write_text('{"since": "2026-08-24T00:00:00+00:00"}',
                                            encoding='utf-8')
    assert tool.read_counters(tmp_path)[1].endswith('no unit counters')
