"""MC-892 U0: an alarm on the CLI's own cut of the always-loaded index.

The Claude CLI loads only the part of MEMORY.md before its size limit and
drops the lines after it. 771 sessions between 2026-08-01 and 2026-12-18
started with trailing index lines missing and nothing reported it: the index
header said nothing truncates the file.

`tools/memory-eval/index_cap_rule.py` is the rule; `memory_health.report`
runs it with the other weekly rules and mails a finding once per crossing.
What these tests pin: the count is characters of the raw file (carriage
returns included, bytes not), the alarm starts 256 characters before the cut,
and one crossing is one mail.
"""
import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
EVAL_DIR = PROJECT_ROOT / 'tools' / 'memory-eval'

P = {'id': 'p1'}


@pytest.fixture(scope='module')
def cap():
    if str(EVAL_DIR) not in sys.path:
        sys.path.insert(0, str(EVAL_DIR))
    return importlib.import_module('index_cap_rule')


def _index(n_chars, eol='\n'):
    """An index of exactly `n_chars` characters, in 150-character lines (so
    one near the character limit is well under the 200-line limit)."""
    line = '- ' + 'x' * (148 - len(eol))
    body = eol.join([line] * (n_chars // 150 + 2))
    return body[:n_chars - 1] + 'z'


def _write(tmp_path, text):
    p = tmp_path / 'MEMORY.md'
    p.write_bytes(text.encode('utf-8'))
    return p


# ── the rule ────────────────────────────────────────────────────────────────

def test_a_25001_character_index_raises_a_finding(cap, tmp_path):
    """The plan's test. Before this unit no rule looked at the cut at all."""
    rule = cap.rule_index_cap(cap.measure(_write(tmp_path, _index(25_001))))
    assert rule['finding'] is not None
    assert 'FINDING' in rule['status'] and '25,001' in rule['status']
    assert 'over' in rule['finding']['subject']


def test_the_alarm_starts_256_characters_before_the_cut(cap, tmp_path):
    assert cap.ALARM_MARGIN_CHARS == 256
    edge = cap.CLI_CUT_CHARS - cap.ALARM_MARGIN_CHARS
    quiet = cap.rule_index_cap(cap.measure(_write(tmp_path, _index(edge - 1))))
    assert quiet['finding'] is None and '-> ok' in quiet['status']
    near = cap.rule_index_cap(cap.measure(_write(tmp_path, _index(edge))))
    assert near['finding'] is not None
    assert 'within' in near['finding']['subject']
    assert 'over' not in near['finding']['subject']


def test_the_cut_is_the_measured_limit_and_has_one_definition(cap):
    """MC-1134 measured it by running the CLI: 25,000 characters load whole,
    25,001 lose a line, and line 201 is dropped. The rule and the repair
    (`mc.memory_index_fit`) share the numbers. The CLI prints the character
    limit as "24.4KB"."""
    from mc import memory_index_fit as fit
    assert cap.CLI_CUT_CHARS == fit.CLI_CUT_CHARS == 25_000
    assert cap.CLI_CUT_LINES == fit.CLI_CUT_LINES == 200
    assert f'{cap.CLI_CUT_CHARS / 1024:.1f}' == '24.4'
    assert not hasattr(cap, 'CLI_CUT_RANGE')


def test_an_index_of_exactly_the_limit_is_near_not_over(cap, tmp_path):
    rule = cap.rule_index_cap(cap.measure(_write(tmp_path, _index(25_000))))
    assert 'within 0 characters' in rule['finding']['subject']


def test_line_201_is_over_the_cut_however_small_the_file(cap, tmp_path):
    """The CLI's second limit. 201 lines of 10 characters is 2 KB and the
    rule used to call it ok while its last line reached no chat."""
    ok = cap.rule_index_cap(cap.measure(_write(tmp_path, '\n'.join(['- short'] * 200))))
    assert ok['finding'] is None and '-> ok' in ok['status']
    over = cap.rule_index_cap(cap.measure(_write(tmp_path, '\n'.join(['- short'] * 201))))
    assert over['finding']['subject'] == 'memory index is 1 line over the CLI cut'
    assert '201 lines, 1 OVER the cut -> FINDING' in over['status']
    assert 'first 200 lines or 25,000 characters' in over['finding']['body']


def test_carriage_returns_count(cap, tmp_path):
    """Measured 2026-12-12: an index of 24,965 characters without its carriage
    returns, 25,114 with them, was cut. Counting it the first way reads as
    fitting."""
    lf = _index(cap.CLI_CUT_CHARS - 300)
    crlf = lf.replace('\n', '\r\n')
    assert cap.rule_index_cap(cap.measure(_write(tmp_path, lf)))['finding'] is None
    got = cap.measure(_write(tmp_path, crlf))
    assert got['chars'] == len(lf) + lf.count('\n') and got['carriage_returns'] == lf.count('\n')
    assert cap.rule_index_cap(got)['finding'] is not None


def test_characters_are_counted_not_bytes(cap, tmp_path):
    """The same cut state held 25,209 bytes in the part the CLI kept, so the
    limit is not in bytes. An em dash is one character and three bytes."""
    text = _index(20_000).replace('x', '—', 3_000)
    assert len(text.encode('utf-8')) == 26_000
    got = cap.measure(_write(tmp_path, text))
    assert got['chars'] == 20_000 and got['bytes'] == 26_000
    assert cap.rule_index_cap(got)['finding'] is None


def test_a_character_outside_the_basic_plane_counts_twice(cap, tmp_path):
    """The CLI is JavaScript: its string length is UTF-16 units."""
    assert cap.measure(_write(tmp_path, 'a\U0001F600b'))['chars'] == 4


def test_surrounding_blank_space_is_not_counted(cap, tmp_path):
    got = cap.measure(_write(tmp_path, '\n\n' + _index(1_000) + '\r\n\r\n'))
    assert got['chars'] == 1_000


def test_no_index_file_is_reported_not_raised(cap, tmp_path):
    rule = cap.rule_index_cap(cap.measure(tmp_path / 'MEMORY.md'))
    assert rule['finding'] is None and 'NOT MEASURED' in rule['status']


def test_an_index_the_cli_does_not_load_is_not_measured(cap, tmp_path):
    """The fallback index (`<project id>.md`) is read by the server, which
    does not cut it."""
    p = tmp_path / 'proj.md'
    p.write_text(_index(30_000), encoding='utf-8')
    rule = cap.rule_index_cap(cap.measure(p))
    assert rule['finding'] is None and 'NOT MEASURED' in rule['status']


def test_an_unreadable_index_is_a_status_line_not_a_crash(cap, tmp_path, capsys):
    (tmp_path / 'MEMORY.md').mkdir()
    rule = cap.rule_index_cap(cap.measure(tmp_path / 'MEMORY.md'))
    assert rule['finding'] is None and 'NOT MEASURED' in rule['status']
    assert 'index_cap_rule' in capsys.readouterr().err


def test_the_mail_body_is_short_and_leads_with_the_verdict(cap, tmp_path):
    for n in (cap.CLI_CUT_CHARS - 10, 25_400):
        body = cap.rule_index_cap(cap.measure(_write(tmp_path, _index(n))))['finding']['body']
        assert len(body.split()) < 200
        assert body.split('\n')[0].startswith('The always-loaded memory index')


# ── inside the weekly run: one mail per crossing ────────────────────────────

@pytest.fixture()
def run(cap, tmp_path, monkeypatch):
    """`memory_health.report` over a temp vault, mailer replaced by a list."""
    import server  # noqa: F401
    from mc import memory as mem
    h = importlib.import_module('memory_health')
    vault = tmp_path / 'vault'
    vault.mkdir()
    monkeypatch.setattr(mem, '_get_memory_path', lambda p: vault / 'MEMORY.md')
    monkeypatch.setattr(h, 'STATE_FILE', tmp_path / 'state' / 'health_state.json')
    snaps = tmp_path / 'snaps'
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime('%Y%m%dT%H%M%SZ')
    (snaps / f'{stamp}-auto-p1' / 'memory').mkdir(parents=True)
    monkeypatch.setattr(h, 'SNAP_ROOT', snaps)
    monkeypatch.setattr(h, 'measure_canaries', lambda *a, **k: None)
    sent = []

    def mailer(argv):
        sent.append(argv[argv.index('--subject') + 1])
        return 0
    monkeypatch.setattr(h, '_run_mailer', mailer)

    def go(n_chars, notify=True):
        (vault / 'MEMORY.md').write_bytes(_index(n_chars).encode('utf-8'))
        h.report(mem, P, [], set(), 6, 2, notify=notify)
        return [s for s in sent if 'index' in s]
    return go


def test_the_weekly_run_applies_the_rule(run, capsys):
    assert run(25_001, notify=False) == []
    out = capsys.readouterr().out
    assert '(e) index against the CLI cut' in out
    assert 'WOULD SEND 1 mail' in out


def test_one_mail_per_crossing_not_one_per_run(run, cap):
    near = cap.CLI_CUT_CHARS - 100
    assert len(run(near)) == 1
    assert len(run(near + 20)) == 1, 'still inside the margin: mailed a second run'
    assert len(run(25_100)) == 2, 'going over the cut is a second crossing'
    assert len(run(25_300)) == 2, 'still over: mailed again'
    assert len(run(near)) == 2, 'coming back under the cut, still near, is not news'
    assert len(run(20_000)) == 2
    assert len(run(near)) == 3, 'cleared and recurred: must be told again'


def test_under_the_margin_nothing_is_sent(run, cap):
    assert run(cap.CLI_CUT_CHARS - cap.ALARM_MARGIN_CHARS - 1) == []
