"""MC-1134 U1: the always-loaded index is held inside what the Claude CLI loads.

The CLI loads the first 200 lines or 25,000 characters of MEMORY.md and drops
whole lines after that; only the agent is told. `mc.memory_index_fit` measures
the file the way the CLI does and, at the one point every managed write
passes (`mc.memory._commit_managed_entry`), repairs an index that is being
cut: long lines are shortened first, then the cut lines move to the fold
file, and no line is lost.

The `cli_view` cases are the rows of the table in
docs/MEMORY_INDEX_OWNER_SPEC.md 2.3, built with the same generator the probe
used and pinned to what the CLI did with each. The `commit` tests drive the
real writer against a MEMORY.md in a temp folder; no real memory folder is
resolved or touched.
"""
import importlib
import threading

import pytest

import mc.memory_index_fit as fit
import mc.memory_index_guard as g
from mc import health_notice

DAY = '2026-12-24'
E = '\U0001F600'
FOLD = g.FOLD_FILE


def make_index(n_lines, line_chars, filler='x', eol='\n', last_extra=0):
    """The probe's generator (docs/_journal/d01c0e9d-probes/mc1134_cap_probe.py):
    n_lines lines of exactly line_chars characters, each starting `- L0001|`."""
    lines = []
    for i in range(1, n_lines + 1):
        head = f'- L{i:04d}|'
        pad = line_chars - len(head) + (last_extra if i == n_lines else 0)
        lines.append(head + (filler * (pad // len(filler) + 1))[:pad])
    return eol.join(lines) + eol


class FakePush:
    def __init__(self):
        self._notif_lock = threading.Lock()
        self.rows, self.raised = [], []

    def _append_notification(self, **kw):
        self.rows.append(kw)
        self.raised.append(kw)
        return True

    def _notify_push(self, title, body, **kw):
        pass

    def _load_notifications(self):
        return list(self.rows)

    def _save_notifications(self, items):
        self.rows = list(items)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(g, 'today', lambda: DAY)
    monkeypatch.setattr(fit, 'NOTICES_IN_THREAD', False)
    monkeypatch.setattr(fit, '_told', {})
    # The repair is off by default; most tests here are about the repair.
    monkeypatch.setitem(fit.state.CONFIG, fit.CONFIG_KEY, 'repair')


@pytest.fixture
def push(tmp_path, monkeypatch):
    p = FakePush()
    monkeypatch.setattr(health_notice, '_path', tmp_path / 'health_alarms.json')
    monkeypatch.setattr(health_notice, '_push', p)
    monkeypatch.setattr(health_notice, '_wants_push', None)
    return p


@pytest.fixture
def vault(tmp_data_dir, tmp_path, monkeypatch):
    """-> (mc.memory, project, path of a MEMORY.md in a temp folder)."""
    srv = importlib.import_module('server')
    importlib.reload(srv)        # puts the default setting back
    import mc.memory as m
    monkeypatch.setitem(m.state.CONFIG, fit.CONFIG_KEY, 'repair')
    folder = tmp_path / 'vault'
    folder.mkdir()
    mp = folder / 'MEMORY.md'
    monkeypatch.setattr(m, '_get_memory_path', lambda p: mp)
    return m, {'id': 'fitproj', 'name': 'Fit Project'}, mp


def _put(mp, text):
    """Write the index the way an agent's own file tool does: these bytes."""
    mp.write_bytes(text.encode('utf-8'))


def _disk(mp):
    return fit.cli_view(mp.read_bytes().decode('utf-8'))


def _index_lines(mp):
    return mp.read_text(encoding='utf-8').splitlines()


def _fold_text(mp):
    f = mp.parent / FOLD
    return f.read_text(encoding='utf-8') if f.exists() else ''


def _all_kept(original, mp):
    """Every line of `original` that holds text is whole in the index or in
    the fold file."""
    have = {ln.strip() for ln in _index_lines(mp)}
    have |= {ln.strip() for ln in _fold_text(mp).splitlines()}
    return [ln for ln in original.splitlines() if ln.strip() and ln.strip() not in have]


def _over_chars(n_lines=175, line_chars=150):
    """An index over the character limit with no line over 200 bytes: three
    lines of heading and 175 lines of 150 characters, 26,442 characters."""
    return '# Index\n\n## Notes\n' + make_index(n_lines, line_chars)


# ── what the CLI loads: every measured row ───────────────────────────────────

MEASURED = [
    # (case, text, lines the CLI delivered)
    ('ascii_25950_150lines', make_index(150, 172), 144),
    ('ascii_25000_lf', make_index(125, 199), 125),
    ('ascii_25001_lf', make_index(125, 199, last_extra=1), 125),
    ('ascii_25002_lf', make_index(125, 199, last_extra=2), 124),
    ('ascii_25000_no_final_lf', make_index(125, 199, last_extra=1)[:-1], 125),
    ('ascii_25001_no_final_lf', make_index(125, 199, last_extra=2)[:-1], 124),
    ('ascii_25010_lf', make_index(125, 199, last_extra=10), 124),
    ('multibyte_25000chars', make_index(125, 199, filler='\u2014'), 125),
    ('multibyte_25200chars', make_index(126, 199, filler='\u2014'), 125),
    ('astral_13125codepoints_25125utf16', make_index(125, 200, filler=E), 63),
    ('crlf_124lines_24924', make_index(124, 199, eol='\r\n'), 124),
    ('crlf_125lines_25125', make_index(125, 199, eol='\r\n'), 124),
    ('lines_200', make_index(200, 30), 200),
    ('lines_201', make_index(201, 30), 200),
    ('lines_200_plus_blank_tail', make_index(200, 30) + '\n\n', 200),
]


@pytest.mark.parametrize('case,text,delivered', MEASURED, ids=[c[0] for c in MEASURED])
def test_cli_view_matches_what_the_cli_did(case, text, delivered):
    view = fit.cli_view(text)
    assert view.kept_lines == delivered
    whole = delivered == len(text.strip().split('\n'))
    assert view.cut is (not whole)
    assert view.first_dropped == (0 if whole else delivered + 1)


def test_the_table_rows_are_the_sizes_the_spec_states():
    """The generator is the probe's: the sizes in the spec's table hold."""
    by = {c: t for c, t, _d in MEASURED}
    assert len(by['ascii_25000_lf']) == 25_000
    assert len(by['multibyte_25000chars'].encode('utf-8')) == 72_750
    assert len(by['multibyte_25200chars'].encode('utf-8')) == 73_332
    astral = by['astral_13125codepoints_25125utf16']
    assert len(astral) == 25_125 and fit._u16(astral) == 49_125
    assert len(by['crlf_124lines_24924']) == 24_924
    assert len(by['crlf_125lines_25125']) == 25_125


def test_the_limits_are_the_measured_ones():
    assert (fit.CLI_CUT_CHARS, fit.CLI_CUT_LINES) == (25_000, 200)
    assert fit.CLI_VERSION_MEASURED == '2.1.357'


def test_a_text_mode_write_is_measured_as_it_lands_on_disk():
    """125 lines of 199 characters is 25,000 characters as a string and fits.
    Written by a text-mode writer on Windows each line end is two bytes, the
    CLI counts both, and the last line is dropped. Measuring the string alone
    calls that file fine."""
    text = make_index(125, 199)
    assert not fit.cli_view(text).cut
    as_written = fit.cli_view(text, crlf=True)
    assert as_written.cut and as_written.kept_lines == 124
    assert as_written == fit.cli_view(text.replace('\n', '\r\n'))


def test_an_empty_index_is_not_cut():
    assert not fit.cli_view('').cut and not fit.cli_view(' \n\n').cut


# ── the plan: shorten first, then move ───────────────────────────────────────

def _long_line(i, n=320):
    body = f'- [Note {i:03d}](note_{i:03d}.md) and [[other-{i:03d}]] '
    return body + ('word ' * 80)[:n - len(body)].rstrip()


def test_shortening_runs_before_any_line_moves_and_stops_when_it_fits():
    text = '# Index\n\n' + '\n'.join(_long_line(i) for i in range(90))
    assert fit.cli_view(text).cut
    res = fit.plan(text)
    assert res.changed and not res.error
    assert res.moved == [], 'a line left while shortening alone could fit the file'
    assert 0 < len(res.shortened) < 90, 'it shortened past the point of fitting'
    assert not res.after.cut
    for full, short in res.shortened:
        assert g.nbytes(short) <= g.LINE_BYTE_CAP < g.nbytes(full)
        i = full.split('](note_')[1][:3]
        assert f'(note_{i}.md)' in short and f'[[other-{i}]]' in short
    assert g.has_pointer(res.text)


def test_the_longest_lines_are_shortened_first():
    lines = [_long_line(i, 210 + i * 4) for i in range(110)]
    res = fit.plan('# Index\n\n' + '\n'.join(lines))
    assert res.shortened and not res.moved
    shortest_cut = min(g.nbytes(full) for full, _s in res.shortened)
    left_whole = [ln for ln in res.text.splitlines() if g.nbytes(ln) > g.LINE_BYTE_CAP]
    assert left_whole and max(g.nbytes(ln) for ln in left_whole) <= shortest_cut


def test_with_no_long_line_the_cut_lines_move_and_one_pointer_is_left():
    text = _over_chars()
    before = fit.cli_view(text)
    assert before.cut
    res = fit.plan(text)
    assert res.shortened == [] and res.moved
    assert not res.after.cut
    kept = res.text.splitlines()
    assert kept[-1] == fit.fit_pointer()
    assert sum(1 for ln in kept if g.has_pointer(ln)) == 1
    # The lines that left are the ones at the end, in order, unchanged.
    assert text.rstrip().split('\n')[-len(res.moved):] == res.moved
    # No more left than the CLI was dropping, plus room for the pointer.
    assert before.dropped_lines <= len(res.moved) <= before.dropped_lines + 3
    assert res.context == '## Notes'


def test_over_the_line_limit_moves_lines_and_shortens_none():
    text = make_index(230, 30)
    res = fit.plan(text)
    assert res.shortened == []
    assert len(res.text.split('\n')) == fit.CLI_CUT_LINES
    assert len(res.moved) == 31            # 30 past the cut, 1 for the pointer
    assert res.moved[0].startswith('- L0200|') and res.moved[-1].startswith('- L0230|')


def test_an_index_that_fits_is_returned_as_it_was():
    text = '# Index\n\n' + '\n'.join(_long_line(i) for i in range(40)) + '\n'
    res = fit.plan(text)
    assert not res.changed and res.text == text and not res.error


def test_a_planned_text_plans_to_itself():
    for text in (_over_chars(), make_index(230, 30),
                 '# Index\n\n' + '\n'.join(_long_line(i) for i in range(90))):
        once = fit.plan(text)
        again = fit.plan(once.text)
        assert once.changed and not again.changed and again.text == once.text


def test_structure_is_never_shortened():
    """A heading, a table row, a line in a code fence and an HTML comment cut
    short stop meaning what they meant. Only the plain long lines are cut."""
    long = 'y' * 300
    keep = ['# ' + long, '| ' + long + ' |', '```', long, '```', '<!-- ' + long + ' -->']
    text = '\n'.join(keep) + '\n' + '\n'.join(_long_line(i) for i in range(90))
    res = fit.plan(text)
    assert res.shortened
    out = res.text.split('\n')
    for ln in keep:
        assert ln in out
    assert all(full.startswith('- [Note') for full, _s in res.shortened)


def test_an_existing_pointer_is_reused_not_doubled():
    text = _over_chars().rstrip() + '\n' + g.fold_pointer() + '\n'
    res = fit.plan(text)
    kept = res.text.splitlines()
    assert sum(1 for ln in kept if g.has_pointer(ln)) == 1
    assert kept[-1] == g.fold_pointer()
    assert not any(g.has_pointer(ln) for ln in res.moved)


def test_a_first_line_over_the_limit_is_shortened_like_any_other():
    res = fit.plan('x' * 30_000 + '\nsecond line')
    assert not res.error and res.moved == []
    assert [full for full, _s in res.shortened] == ['x' * 30_000]
    assert not res.after.cut and 'second line' in res.text.split('\n')


def test_a_first_line_that_cannot_be_shortened_is_refused_not_guessed_at():
    """A heading is never cut short, so no whole line of this file can stay."""
    text = '# ' + 'x' * 30_000 + '\nsecond line'
    res = fit.plan(text)
    assert res.error and not res.changed and res.text == text


def test_a_line_end_count_decides_the_plan():
    """Fits as a string, cut once a Windows text-mode write has landed."""
    text = make_index(125, 199)
    assert not fit.plan(text, crlf=False).changed
    res = fit.plan(text, crlf=True)
    assert res.changed and not fit.cli_view(res.text, crlf=True).cut


# ── repair: the fold file first ──────────────────────────────────────────────

def test_repair_writes_the_fold_file_and_returns_the_index_text(tmp_path):
    text = _over_chars()
    res = fit.repair(text, tmp_path / FOLD, crlf=False, project_id='p')
    assert res.changed and res.fold_file == FOLD
    fold = (tmp_path / FOLD).read_text(encoding='utf-8')
    assert fold.startswith('---\n') and 'origin: unattended' in fold
    assert f'## Moved {DAY}' in fold and '(These lines were under "## Notes" in the index.)' in fold
    for ln in res.moved:
        assert ln in fold.splitlines()


def test_repair_keeps_what_the_fold_file_already_held(tmp_path):
    f = tmp_path / FOLD
    f.write_text('earlier content\n', encoding='utf-8')
    fit.repair(_over_chars(), f, crlf=False)
    assert f.read_text(encoding='utf-8').startswith('earlier content\n\n## Moved ')


def test_repair_refuses_nul_bytes_in_either_file(tmp_path):
    f = tmp_path / FOLD
    res = fit.repair(_over_chars() + '\x00', f, crlf=False)
    assert 'NUL' in res.error and not res.changed and not f.exists()
    f.write_bytes(b'a\x00b')
    res = fit.repair(_over_chars(), f, crlf=False)
    assert 'NUL' in res.error and not res.changed and res.text == _over_chars()
    assert f.read_bytes() == b'a\x00b'


def test_repair_never_raises(tmp_path):
    (tmp_path / FOLD).mkdir()                # a folder where the file goes
    res = fit.repair(_over_chars(), tmp_path / FOLD, crlf=False)
    assert res.error and not res.changed and res.text == _over_chars()


# ── the managed commit ───────────────────────────────────────────────────────

def test_commit_fits_a_26000_character_index_and_loses_no_line(vault, push):
    """The spec's before and after: an index of 26,442 characters with no line
    over 200 bytes stayed cut. Now it fits and the moved lines are in the
    fold file."""
    m, p, mp = vault
    text = _over_chars()
    _put(mp, text)
    assert _disk(mp).cut
    m._commit_managed_entry(p)
    assert not _disk(mp).cut
    assert _all_kept(text, mp) == []
    assert '- L0175|' in _fold_text(mp) and g.has_pointer(mp.read_text(encoding='utf-8'))
    # Nothing that was in the part the CLI loaded has changed or moved.
    assert _index_lines(mp)[:100] == text.split('\n')[:100]


def test_commit_shortens_long_lines_and_stores_them_whole(vault, push):
    m, p, mp = vault
    text = '# Index\n\n' + '\n'.join(_long_line(i) for i in range(90)) + '\n'
    _put(mp, text)
    m._commit_managed_entry(p)
    assert not _disk(mp).cut
    assert len(_index_lines(mp)) == 93      # 92 as before, plus the pointer
    fold = _fold_text(mp)
    assert f'## Stored whole {DAY}' in fold and '## Moved' not in fold
    short = [ln for ln in _index_lines(mp) if ln.endswith(' ...')]
    assert short and all(g.nbytes(ln) <= g.LINE_BYTE_CAP for ln in short)
    for ln in text.splitlines():
        if ln.strip() and ln not in _index_lines(mp):
            assert ln in fold.splitlines(), 'a shortened line is not whole in the fold file'


def test_commit_over_both_limits_keeps_every_line_somewhere(vault, push):
    m, p, mp = vault
    text = ('# Index\n\n' + '\n'.join(_long_line(i) for i in range(120))
            + '\n\n## More\n' + make_index(150, 60))
    _put(mp, text)
    m._commit_managed_entry(p)
    view = _disk(mp)
    assert not view.cut and view.lines <= fit.CLI_CUT_LINES
    assert _all_kept(text, mp) == []


def test_a_second_commit_changes_nothing(vault, push, monkeypatch):
    m, p, mp = vault
    _put(mp, _over_chars())
    m._commit_managed_entry(p)
    index, fold = mp.read_bytes(), (mp.parent / FOLD).read_bytes()
    wrote = []
    real = fit._atomic_write_text
    monkeypatch.setattr(fit, '_atomic_write_text',
                        lambda path, text: (wrote.append(path), real(path, text)))
    m._commit_managed_entry(p)
    m._commit_managed_entry(p)
    assert wrote == []
    assert mp.read_bytes() == index and (mp.parent / FOLD).read_bytes() == fold
    assert len([r for r in push.raised if r['title'] == 'Memory index repaired']) == 1


def test_an_index_that_fits_is_never_written(vault, push, monkeypatch):
    """Hand-written lines over 200 bytes stay exactly as written while the
    CLI loads the whole file."""
    m, p, mp = vault
    text = '# Index\n\n' + '\n'.join(_long_line(i) for i in range(40)) + '\n'
    _put(mp, text)
    assert not _disk(mp).cut
    wrote = []
    monkeypatch.setattr(fit, '_atomic_write_text', lambda *a: wrote.append(a))
    monkeypatch.setattr(m, '_atomic_write_text',
                        lambda path, text: wrote.append(path) if path == mp else None)
    m._commit_managed_entry(p)
    assert wrote == [] and mp.read_bytes() == text.encode('utf-8')
    assert not (mp.parent / FOLD).exists() and push.raised == []


def test_by_default_no_file_is_changed_and_a_person_is_told_once(vault, push, monkeypatch):
    m, p, mp = vault
    monkeypatch.delitem(m.state.CONFIG, fit.CONFIG_KEY)
    text = _over_chars()
    _put(mp, text)
    for _ in range(3):
        m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8') and not (mp.parent / FOLD).exists()
    assert len(push.raised) == 1, 'one notice per state, not one per commit'
    row = push.raised[0]
    assert row['title'] == 'Memory index is being cut short'
    assert str(mp) in row['body'] and row['project_id'] == 'fitproj'
    dropped = _disk(mp).dropped_lines
    assert f'the last {dropped} lines reach no chat' in row['body']
    assert '178 lines and 26,442 characters' in row['body']
    assert 'index_cli_fit is "report"' in row['body']
    assert '\u2014' not in row['body'] + row['title']


def test_the_notice_comes_down_when_the_file_fits_and_returns_if_it_is_cut_again(
        vault, push, monkeypatch):
    m, p, mp = vault
    monkeypatch.setitem(m.state.CONFIG, fit.CONFIG_KEY, 'report')
    _put(mp, _over_chars())
    m._commit_managed_entry(p)
    assert health_notice.keys(fit.NOTICE_CUT) == [fit.NOTICE_CUT + 'fitproj']
    _put(mp, '# Index\n\n- one line\n')
    m._commit_managed_entry(p)
    assert health_notice.keys(fit.NOTICE_CUT) == [] and push.rows == []
    _put(mp, _over_chars())
    m._commit_managed_entry(p)
    assert len(push.raised) == 2


def test_a_restart_does_not_repeat_the_notice(vault, push, monkeypatch):
    """The process forgets what it said; the notice state on disk does not."""
    m, p, mp = vault
    monkeypatch.setitem(m.state.CONFIG, fit.CONFIG_KEY, 'report')
    _put(mp, _over_chars())
    m._commit_managed_entry(p)
    monkeypatch.setattr(fit, '_told', {})
    m._commit_managed_entry(p)
    assert len(push.raised) == 1


def test_off_mode_does_nothing(vault, push, monkeypatch):
    m, p, mp = vault
    monkeypatch.setitem(m.state.CONFIG, fit.CONFIG_KEY, 'off')
    text = _over_chars()
    _put(mp, text)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8') and push.raised == []
    assert not (mp.parent / FOLD).exists()


@pytest.mark.parametrize('value', ['fix', 'REPAIRS', 7, True, ['repair']])
def test_an_unknown_setting_reads_as_report_never_as_repair(value, monkeypatch):
    monkeypatch.setitem(fit.state.CONFIG, fit.CONFIG_KEY, value)
    assert fit.fit_mode() == 'report'


def test_the_setting_defaults_to_report_and_takes_three_words(monkeypatch):
    monkeypatch.delitem(fit.state.CONFIG, fit.CONFIG_KEY)
    assert fit.fit_mode() == 'report'
    for word in ('off', 'report', 'repair', ' Repair '):
        monkeypatch.setitem(fit.state.CONFIG, fit.CONFIG_KEY, word)
        assert fit.fit_mode() == word.strip().lower() == fit.validate_mode(word)
    for bad in ('', 'fix', None, 1):
        with pytest.raises(ValueError):
            fit.validate_mode(bad)


def test_the_repair_notice_names_the_file_and_the_counts(vault, push):
    m, p, mp = vault
    _put(mp, _over_chars())
    cut = _disk(mp)
    m._commit_managed_entry(p)
    assert [r['title'] for r in push.raised] == ['Memory index repaired']
    body = push.raised[0]['body']
    moved = len([ln for ln in _fold_text(mp).splitlines() if ln.startswith('- L')])
    assert str(mp) in body and f'had {cut.lines} lines and 26,442 characters' in body
    assert f'only the first {cut.kept_lines} lines' in body
    assert f'Shortened 0 lines and moved {moved} lines to {FOLD}' in body
    assert 'Nothing was deleted.' in body and '\u2014' not in body
    # Not a health alarm: it is news of a repair, and it is not left standing.
    assert health_notice.active() == []


def test_the_fold_file_is_written_before_the_index(vault, push, monkeypatch):
    m, p, mp = vault
    _put(mp, _over_chars())
    order = []
    real = fit._atomic_write_text
    monkeypatch.setattr(fit, '_atomic_write_text',
                        lambda path, text: (order.append(path.name), real(path, text)))
    m._commit_managed_entry(p)
    assert order == [FOLD, 'MEMORY.md']


def test_a_crash_between_the_two_writes_leaves_lines_in_both_and_the_next_commit_finishes(
        vault, push, monkeypatch):
    m, p, mp = vault
    text = _over_chars()
    _put(mp, text)
    real = fit._atomic_write_text

    def dies_on_the_index(path, body):
        if path.name == 'MEMORY.md':
            raise OSError('disk went away')
        real(path, body)
    monkeypatch.setattr(fit, '_atomic_write_text', dies_on_the_index)
    m._commit_managed_entry(p)                       # never raises
    assert mp.read_bytes() == text.encode('utf-8'), 'the index was half written'
    assert '- L0175|' in _fold_text(mp)
    monkeypatch.setattr(fit, '_atomic_write_text', real)
    m._commit_managed_entry(p)
    assert not _disk(mp).cut and _all_kept(text, mp) == []
    last = [ln for ln in text.splitlines() if ln.startswith('- L0175|')][0]
    assert _fold_text(mp).splitlines().count(last) == 1, 'the retry stored the line twice'


def test_an_index_written_under_the_repair_is_left_alone(vault, push, monkeypatch):
    """An agent's shell writes the index after the repair was planned and
    before it is written. The repair is dropped: the file keeps the agent's
    bytes, and the lines the repair meant to move are still in the fold file,
    so nothing is lost either way."""
    m, p, mp = vault
    text = _over_chars()
    _put(mp, text)
    theirs = (text + '- a line the agent just added\n').encode('utf-8')
    real = fit.repair

    def repair_then_agent_writes(*a, **k):
        res = real(*a, **k)
        mp.write_bytes(theirs)
        return res
    monkeypatch.setattr(fit, 'repair', repair_then_agent_writes)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == theirs
    assert [r['title'] for r in push.raised] == []
    monkeypatch.setattr(fit, 'repair', real)
    m._commit_managed_entry(p)                       # the next commit repairs it
    assert not _disk(mp).cut
    assert _all_kept(theirs.decode('utf-8'), mp) == []


def test_an_index_written_since_the_commit_read_it_is_not_overwritten(vault, push, monkeypatch):
    """The other half of the same race: the write lands between the commit's
    own read and the fit check. The commit's stale text must not replace it."""
    m, p, mp = vault
    text = _over_chars()
    _put(mp, text)
    theirs = (text.replace('- L0001|', '- L0001 edited|') + '- added\n').encode('utf-8')
    real = m._write_session_log

    def log_then_agent_writes(*a, **k):
        real(*a, **k)
        mp.write_bytes(theirs)
    monkeypatch.setattr(m, '_write_session_log', log_then_agent_writes)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == theirs and not (mp.parent / FOLD).exists()


def test_what_is_checked_after_the_write_is_the_file_on_disk(vault, push, monkeypatch):
    """Fits as a string. On a machine whose text-mode write puts two bytes at
    a line end the file would land 125 characters longer and be cut, so the
    repair has to plan for the file, and the result is read back from disk."""
    m, p, mp = vault
    text = make_index(125, 199).rstrip('\n') + '  \n'      # the commit rewrites it
    _put(mp, text)
    assert not _disk(mp).cut
    monkeypatch.setattr(fit, 'platform_crlf', lambda: True)

    def windows_write(path, body):
        path.write_bytes(body.replace('\n', '\r\n').encode('utf-8'))
    monkeypatch.setattr(fit, '_atomic_write_text', windows_write)
    monkeypatch.setattr(m, '_atomic_write_text', windows_write)
    m._commit_managed_entry(p)
    raw = mp.read_bytes()
    assert b'\r\n' in raw and not fit.cli_view(raw.decode('utf-8')).cut
    assert _all_kept(text, mp) == []


def test_a_file_cut_only_by_its_carriage_returns_is_rewritten_without_moving_a_line(
        vault, push, monkeypatch):
    """124 whole lines reach a chat from this file though its text is exactly
    25,000 characters: the carriage returns are counted. Where the writer puts
    one byte at a line end, rewriting it is the whole repair."""
    m, p, mp = vault
    text = make_index(125, 199)
    mp.write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
    assert _disk(mp).cut
    monkeypatch.setattr(fit, 'platform_crlf', lambda: False)
    monkeypatch.setattr(fit, '_atomic_write_text',
                        lambda path, body: path.write_bytes(body.encode('utf-8')))
    m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8')
    assert not (mp.parent / FOLD).exists()
    assert 'No line was shortened or moved' in push.raised[0]['body']


def test_an_index_no_line_of_which_can_stay_is_reported_and_left(vault, push):
    m, p, mp = vault
    text = '# ' + 'x' * 30_000 + '\nsecond line\n'
    _put(mp, text)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8') and not (mp.parent / FOLD).exists()
    assert [r['title'] for r in push.raised] == ['Memory index is being cut short']
    assert 'It needs a person to shorten it.' in push.raised[0]['body']


def test_an_index_the_cli_does_not_load_is_not_repaired(tmp_data_dir, push):
    """The fallback index (`<project id>.md`) is read by the server, whole."""
    srv = importlib.import_module('server')
    importlib.reload(srv)
    import mc.memory as m
    p = {'id': 'fallbackproj'}
    mp = m._get_memory_path(p)
    assert mp.name != 'MEMORY.md'
    mp.parent.mkdir(parents=True, exist_ok=True)
    text = make_index(230, 30)
    _put(mp, text)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8') and push.raised == []


def test_the_commit_still_never_raises_when_the_fit_check_does(vault, push, monkeypatch):
    m, p, mp = vault
    text = _over_chars()
    _put(mp, text)
    monkeypatch.setattr(fit, 'cli_view', lambda *a, **k: 1 / 0)
    m._commit_managed_entry(p)
    assert mp.read_bytes() == text.encode('utf-8')


# ── the refusal the server's own writers get ─────────────────────────────────

def test_a_budget_raised_over_the_cli_limit_cannot_produce_a_cut_file(vault, monkeypatch):
    m, _p, mp = vault
    monkeypatch.setitem(m.state.CONFIG, 'index_byte_budget', 200_000)
    over_lines, over_chars = make_index(201, 30), make_index(130, 199)
    for text in (over_lines, over_chars):
        ov = m._index_overflow(text, mp)
        assert ov is not None and ov[0] == len(text.encode('utf-8')) and ov[2] > 0
        assert ov[0] == ov[1] + ov[2]
        with pytest.raises(m.MemoryCapExceeded) as ex:
            m._enforce_index_cap(text, mp)
        assert 'Claude CLI loads the first 200 lines or 25,000 characters' in ex.value.detail
    assert m._index_overflow(over_lines) is not None, 'no path given: the check applies'
    assert m._index_overflow(make_index(100, 100), mp) is None
    # The byte budget still answers first and with its own numbers.
    monkeypatch.setitem(m.state.CONFIG, 'index_byte_budget', 100)
    assert m._index_overflow('x' * 150, mp) == (150, 100, 50)


def test_the_cli_check_skips_an_index_the_cli_never_loads_and_the_off_setting(vault, monkeypatch):
    m, _p, mp = vault
    monkeypatch.setitem(m.state.CONFIG, 'index_byte_budget', 200_000)
    text = make_index(201, 30)
    assert m._index_overflow(text, mp.parent / 'someproject.md') is None
    monkeypatch.setitem(m.state.CONFIG, fit.CONFIG_KEY, 'off')
    assert m._index_overflow(text, mp) is None


def test_put_memory_refuses_a_text_the_cli_would_cut(vault, monkeypatch, tmp_path):
    """The dashboard editor's save: 201 short lines are far under the byte
    budget and used to be written, with line 201 reaching no chat."""
    m, p, mp = vault
    import json
    import server
    from mc.blueprints import project_routes as pr
    data_dir = tmp_path / 'projects'
    data_dir.mkdir()
    (data_dir / 'fitproj.json').write_text(json.dumps({**p, 'status': 'active'}), encoding='utf-8')
    monkeypatch.setattr(pr, 'load_project', lambda pid: dict(p) if pid == 'fitproj' else None)
    monkeypatch.setattr(pr, '_get_memory_path', lambda _p: mp)
    _put(mp, 'unchanged\n')
    client = server.app.test_client()
    r = client.put('/api/project/fitproj/memory', json={'content': make_index(201, 30)},
                   headers={'Origin': 'http://localhost:5199'})
    assert r.status_code == 413, r.get_data(as_text=True)
    body = r.get_json()
    assert body['error'] == 'index budget exceeded'
    assert '201 lines' in body['detail'] and 'last 1 line would reach no chat' in body['detail']
    assert mp.read_bytes() == b'unchanged\n'
    ok = client.put('/api/project/fitproj/memory', json={'content': make_index(200, 30)},
                    headers={'Origin': 'http://localhost:5199'})
    assert ok.status_code == 200, ok.get_data(as_text=True)


# ── the setting and the weekly rule share one definition ─────────────────────

def test_the_setting_is_in_the_defaults_and_the_editable_keys(tmp_data_dir):
    srv = importlib.import_module('server')
    importlib.reload(srv)
    from mc import state
    from mc.blueprints import settings_routes
    assert state.CONFIG.get('index_cli_fit') == 'report'
    assert 'index_cli_fit' in settings_routes._CONFIG_EDITABLE_KEYS


def test_the_weekly_rule_uses_these_limits():
    import sys
    from pathlib import Path
    eval_dir = Path(__file__).parent.parent / 'tools' / 'memory-eval'
    if str(eval_dir) not in sys.path:
        sys.path.insert(0, str(eval_dir))
    rule = importlib.import_module('index_cap_rule')
    assert rule.CLI_CUT_CHARS == fit.CLI_CUT_CHARS
    assert rule.CLI_CUT_LINES == fit.CLI_CUT_LINES
    assert rule.CLI_INDEX_NAME == fit.CLI_INDEX_NAME
