"""ML30, part 1 (MC-1179 pass 03): a `later` decision is consulted BEFORE the
recurrence-threshold test.

`_evaluate_candidate` looked at a `later` suppression only below the
threshold, where both arms returned None anyway. Above it the stored
`wait_until_recurrence` was never read, so a pattern the human deferred came
back as a proposal at the very next recurrence.
"""
from __future__ import annotations

import pytest

from mc import distiller

EXACT, COARSE = 'abc' + 'e' * 13, 'c' * 16


def _eval(kind, count, suppressions=None):
    sids = {f's{i}' for i in range(count)}
    base = {'kind': kind, 'exact': EXACT, 'coarse': COARSE,
            'scope_tag': 'project-specific', 'summary': 'x'}
    window = [dict(base, sid=s) for s in sorted(sids)]
    return distiller._evaluate_candidate(
        kind=kind, exact=EXACT, coarse=COARSE,
        kind_exact={(kind, EXACT): sids}, kind_coarse={(kind, COARSE): sids},
        suppressions=suppressions or {}, outbox={},
        min_rec=3, pref_min_rec=1, dedupe_days=7,
        window_signals=window, new_signals=window)


@pytest.mark.parametrize('kind,artifact', [('topic', 'skill'),
                                           ('preference', 'preference')])
def test_later_holds_above_the_threshold_until_the_stored_recurrence(kind, artifact):
    later = {f'{EXACT}:{artifact}': {'decision': 'later',
                                     'wait_until_recurrence': 5}}
    assert _eval(kind, 3) is not None            # control: over the threshold
    assert _eval(kind, 3, later) is None         # deferred: threshold crossed
    assert _eval(kind, 4, later) is None         # still short of the stored 5
    cand = _eval(kind, 5, later)                 # the stored recurrence reached
    assert cand is not None and cand['kind'] == artifact
    assert cand['recurrence_exact'] == 5


def test_recorded_later_is_honoured_until_one_more_recurrence(monkeypatch):
    """End to end through the real writer. The proposal appears at the
    threshold of three sightings; the human answers `later`; the writer stores
    "wait for one more". The same three sightings then propose nothing, and
    the fourth proposes it again."""
    store = {'signals': [
        {'kind': 'topic', 'exact': EXACT, 'coarse': COARSE, 'sid': f's{i}',
         'ts': '2099-01-01T00:00:00+00:00'} for i in range(3)]}
    monkeypatch.setattr(distiller, '_read_skill_stats_for_update', lambda pid: store)
    monkeypatch.setattr(distiller, '_write_skill_stats', lambda pid, st: None)
    monkeypatch.setattr(distiller, '_filter_window', lambda sigs, days: list(sigs))
    monkeypatch.setattr(distiller, '_now_iso', lambda: '2099-01-01T00:00:00+00:00')
    monkeypatch.setattr(distiller, '_config_get', lambda k, dflt=None: dflt)
    body, status = distiller._record_push_decision(
        'p1', f'{EXACT}:skill', 'skill', 'later', EXACT, COARSE)
    assert status == 200 and body['accepted'] is True
    supp = store['suppressions']
    assert supp[f'{EXACT}:skill']['wait_until_recurrence'] == 4

    assert _eval('topic', 3, supp) is None
    cand = _eval('topic', 4, supp)
    assert cand is not None and cand['kind'] == 'skill'


def test_a_no_still_wins_and_an_unreadable_wait_waits_for_nothing():
    key = f'{EXACT}:skill'
    assert _eval('topic', 9, {key: {'decision': 'no'}}) is None
    assert _eval('topic', 3, {key: {'decision': 'later',
                                    'wait_until_recurrence': 'soon'}}) is not None
    assert _eval('topic', 3, {key: {'decision': 'later'}}) is not None


def test_later_below_the_threshold_is_still_not_a_candidate():
    key = f'{EXACT}:skill'
    assert _eval('topic', 2, {key: {'decision': 'later',
                                    'wait_until_recurrence': 1}}) is None
