"""Unit 15A: a Desk store that predates Autopilot carries over with Autopilot off.

Every store here lives in tmp_path. Nothing reads or writes data/.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from mc import desk, desk_autopilot
from mc import desk_autopilot_carry_over as carry

SERVER = Path(__file__).resolve().parent.parent / 'server.py'


@pytest.fixture(autouse=True)
def store_path(tmp_path, monkeypatch):
    path = tmp_path / 'desk.json'
    monkeypatch.setattr(desk, 'STORE_PATH', path)
    monkeypatch.setattr(desk, 'SIGNALS_PATH', tmp_path / 'signals.jsonl')
    return path


def _plan(accounts=('x:test',), per_week=3, end='2027-02-09'):
    return {'accounts': list(accounts), 'cadence': {'per_week': per_week},
            'end': {'date': end, 'post_cap': 10}}


def _make(title, *, state='draft', start=False):
    camp = desk.create_campaign(title, 'A brief', voiceless_ok=True, project_id='alpha', state=state,
                                plan=_plan(), term={'index': 1, 'starts': '2026-12-01',
                                                    'ends': '2027-02-09', 'post_cap': 10})
    if start:
        started = desk.start_campaign(camp['id'], today='2026-12-01')
        assert started is not None
        camp = started
    return camp['id']


def _raw(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def _put(path: Path, store: dict) -> None:
    path.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding='utf-8')


def _copies(path: Path) -> list[Path]:
    return sorted(path.parent.glob(path.name + carry.COPY_INFIX + '*'))


def _without_key(store: dict) -> dict:
    out = copy.deepcopy(store)
    out.pop(carry.KEY, None)
    return out


def _legacy_store(path: Path) -> dict:
    """Every campaign shape the Desk tests build, in one store."""
    draft = _make('Draft one')
    _make('Proposed one', state='proposed')
    running = _make('Running one', start=True)
    paused = _make('Paused one', start=True)
    done = _make('Done one', start=True)
    dropped = _make('Dropped one')
    store = _raw(path)
    store['campaigns'][paused].update(state='paused', pre_pause_state='running')
    store['campaigns'][done]['state'] = 'done'
    store['campaigns'][dropped]['state'] = 'dropped'
    # the v1 shape `_migrate_campaign_record` still reads on every load
    store['campaigns'][draft].update(setup={'step': 'plan', 'done': []},
                                     goal={'outcome': 'installs', 'tracked': True})
    store['ledger'] = [{'id': 'led-1', 'platform': 'x', 'voice': 'personal', 'body': 'Hello',
                        'published_at': '2026-12-02T10:00:00Z', 'campaign_id': running}]
    _put(path, store)
    return _raw(path)


def _live_shapes(path: Path) -> dict:
    """Three synthetic copies of the live campaigns described in RATIONALE.md."""
    paused_never_started = _make('Clayrune: first 30 new installs')
    approved_seven_times = _make('Mobile Test campaign', start=True)
    own_words = _make('In their own words', start=True)
    store = _raw(path)
    store['campaigns'][paused_never_started].update(state='paused')
    store['campaigns'][own_words]['plan'] = _plan(accounts=['a1', 'a2', 'a3', 'a4', 'a5'], per_week=3,
                                                  end='2027-02-09')
    approvals = store['campaigns'][approved_seven_times]['approvals']
    store['campaigns'][approved_seven_times]['approvals'] = approvals * 7
    store['campaigns'][own_words]['how'] = {}      # no spend ceiling
    _put(path, store)
    return _raw(path)


# -- what a carry-over does ----------------------------------------------------

def test_a_store_of_every_fixture_shape_carries_over_with_only_the_record_added(store_path):
    before = _legacy_store(store_path)
    result = carry.run()
    after = _raw(store_path)
    assert result['changed'] is True and len(result['campaigns']) == 6
    assert set(after[carry.KEY]['campaigns']) == set(before['campaigns'])
    # nothing but the one record differs: no campaign, post, ledger row, approval or state
    assert _without_key(after) == before


def test_the_three_live_shapes_carry_over_unchanged_and_with_autopilot_off(store_path):
    before = _live_shapes(store_path)
    carry.run()
    after = _raw(store_path)
    assert _without_key(after) == before
    for camp in after['campaigns'].values():
        assert desk_autopilot.grant(camp) is None
        assert 'autopilot_off' not in camp
        assert 'color' not in camp
        assert desk_autopilot.public_state(camp) == {'enabled': False, 'off': None}
        assert desk.v1_campaign(camp)['autopilot'] == {'enabled': False, 'off': None}
    # the old approval stays a record, and the never-started campaign has none
    by_title = {c['title']: c for c in after['campaigns'].values()}
    assert by_title['In their own words']['approved']['by'] == 'human'
    assert len(by_title['Mobile Test campaign']['approvals']) == 7
    assert 'approved' not in by_title['Clayrune: first 30 new installs']
    record = after[carry.KEY]['campaigns']
    assert sorted(r['had_approval'] for r in record.values()) == [False, True, True]


def test_a_paused_campaign_stays_paused_and_keeps_holding_its_posts(store_path):
    _legacy_store(store_path)
    carry.run()
    camps = _raw(store_path)['campaigns']
    paused = next(c for c in camps.values() if c['title'] == 'Paused one')
    assert paused['state'] == 'paused' and paused['pre_pause_state'] == 'running'
    refusal = desk_autopilot.campaign_hold(paused, paused['id'])
    assert getattr(refusal, 'code', None) == 'campaign_held'


def test_the_dated_copy_is_written_before_any_change_and_matches_the_old_bytes(store_path, monkeypatch):
    _legacy_store(store_path)
    old = store_path.read_bytes()
    seen = {}
    real = carry._atomic_write_text

    def spy(path, text, *args, **kwargs):
        seen['copies'] = [p.read_bytes() for p in _copies(store_path)]
        seen['store'] = store_path.read_bytes()
        return real(path, text, *args, **kwargs)

    monkeypatch.setattr(carry, '_atomic_write_text', spy)
    result = carry.run()
    assert seen['copies'] == [old] and seen['store'] == old
    assert [p.name for p in _copies(store_path)] == [result['copy']]
    assert _copies(store_path)[0].read_bytes() == old
    assert store_path.read_bytes() != old


def test_running_twice_changes_nothing_the_second_time(store_path):
    _legacy_store(store_path)
    assert carry.run()['changed'] is True
    once, copies = store_path.read_bytes(), _copies(store_path)
    second = carry.run()
    assert second['changed'] is False and second['needed'] is False
    assert store_path.read_bytes() == once
    assert _copies(store_path) == copies


def test_the_store_still_loads_and_serves_after_a_carry_over(store_path):
    _legacy_store(store_path)
    carry.run()
    workspace = desk._read_store(strict=True)
    assert workspace[carry.KEY]['copy'].startswith('desk.json.pre-autopilot-')
    desk._write_store(workspace)                      # a later ordinary write keeps the record
    assert carry.KEY in _raw(store_path)
    assert carry.run()['changed'] is False


# -- stores that are left alone ------------------------------------------------

def _assert_untouched(path: Path, result: dict) -> None:
    assert result['changed'] is False
    assert _copies(path) == []


def test_a_store_that_already_has_the_new_shape_is_untouched(store_path):
    _legacy_store(store_path)
    carry.run()
    for name in _copies(store_path):
        name.unlink()
    snapshot = store_path.read_bytes()
    _assert_untouched(store_path, carry.run())
    assert store_path.read_bytes() == snapshot


def test_a_store_with_a_live_grant_is_untouched(store_path):
    _legacy_store(store_path)
    store = _raw(store_path)
    camp = next(c for c in store['campaigns'].values() if c['title'] == 'Running one')
    camp['approved']['autopilot'] = {'enabled': True, 'agent': 'global:writer', 'destinations': {},
                                     'excluded_versions': []}
    _put(store_path, store)
    snapshot = store_path.read_bytes()
    _assert_untouched(store_path, carry.run())
    assert store_path.read_bytes() == snapshot


def test_a_store_with_an_autopilot_off_record_is_untouched(store_path):
    _legacy_store(store_path)
    store = _raw(store_path)
    next(iter(store['campaigns'].values()))['autopilot_off'] = {'reason': 'x', 'code': 'turned_off',
                                                                'at': '2026-12-08T00:00:00Z'}
    _put(store_path, store)
    snapshot = store_path.read_bytes()
    _assert_untouched(store_path, carry.run())
    assert store_path.read_bytes() == snapshot


@pytest.mark.parametrize('content', [None, '{"campaigns": {}}', '{not json', '[]'])
def test_a_missing_empty_or_unreadable_store_is_left_alone(store_path, content):
    if content is not None:
        store_path.write_text(content, encoding='utf-8')
    before = store_path.read_bytes() if content is not None else None
    result = carry.run()
    _assert_untouched(store_path, result)
    assert (store_path.read_bytes() if content is not None else None) == before


def test_no_wired_store_path_does_nothing(monkeypatch):
    monkeypatch.setattr(desk, 'STORE_PATH', None)
    assert carry.run()['changed'] is False


# -- dry run and failure -------------------------------------------------------

def test_a_dry_run_reports_the_count_and_writes_nothing(store_path):
    _legacy_store(store_path)
    snapshot = store_path.read_bytes()
    result = carry.run(dry_run=True)
    assert result['needed'] is True and len(result['campaigns']) == 6 and result['changed'] is False
    assert store_path.read_bytes() == snapshot and _copies(store_path) == []


def test_a_failed_copy_leaves_the_store_as_it_was(store_path, monkeypatch):
    _legacy_store(store_path)
    snapshot = store_path.read_bytes()

    def boom(*_a, **_k):
        raise OSError('disk full')

    monkeypatch.setattr(carry, '_dated_copy', boom)
    result = carry.run()
    assert result['changed'] is False
    assert store_path.read_bytes() == snapshot


def test_a_failed_write_leaves_the_store_as_it_was(store_path, monkeypatch):
    _legacy_store(store_path)
    snapshot = store_path.read_bytes()

    def boom(*_a, **_k):
        raise OSError('locked')

    monkeypatch.setattr(carry, '_atomic_write_text', boom)
    assert carry.run()['changed'] is False
    assert store_path.read_bytes() == snapshot


def test_a_second_copy_never_overwrites_the_first(store_path):
    _legacy_store(store_path)
    first = carry._dated_copy(store_path, b'one')
    second = carry._dated_copy(store_path, b'two')
    assert first != second and first.read_bytes() == b'one' and second.read_bytes() == b'two'


def test_the_copy_name_is_not_a_store_or_project_record(store_path):
    _legacy_store(store_path)
    carry.run()
    name = _copies(store_path)[0].name
    assert not name.endswith(('.json', '.jsonl'))


def test_the_start_up_call_site_and_the_ignore_rule_exist():
    source = SERVER.read_text(encoding='utf-8')
    assert "_boot_phase('desk autopilot carry-over', _desk_carry_over.run)" in source
    ignore = (SERVER.parent / '.gitignore').read_text(encoding='utf-8')
    assert 'data/desk.json.pre-autopilot-*' in ignore
