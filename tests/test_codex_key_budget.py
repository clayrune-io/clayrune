"""Settings, window, ledger and gate of key-billed Codex runs
(docs/CODEX_KEY_BILLING_SPEC.md sections 2, 3 and 5)."""
import json
import subprocess
import sys
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from codex_key_fakes import MODEL, world  # noqa: F401
from mc import codex_key_budget as budget
from mc import codex_key_prices as prices

SOL_RESERVE = prices.reserve_usd(prices.PRICES[MODEL])


# ── prices ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('model,usd', [
    ('gpt-6.3-astra', 3.36), ('gpt-6.2-sol', 0.84), ('gpt-6-luna', 0.042)])
def test_the_reserve_is_one_uncached_full_window_request(model, usd):
    assert prices.reserve_usd(prices.PRICES[model]) == pytest.approx(usd)


def test_a_request_over_the_long_context_line_is_priced_at_the_long_rate():
    row = prices.PRICES[MODEL]
    at = prices.request_usd(row, input_tokens=272_000, cached_tokens=0, output_tokens=1_000)
    over = prices.request_usd(row, input_tokens=272_001, cached_tokens=0, output_tokens=1_000)
    assert at == pytest.approx(0.69)
    assert over == pytest.approx(272_001 * 5e-6 + 1_000 * 15e-6)


def test_a_model_without_a_price_is_never_given_a_neighbours_price():
    assert prices.rates('gpt-6.2-sol-mini') is None
    assert prices.rates('') is None
    assert prices.rates(MODEL, {MODEL: {'input': 0, 'cached': 0, 'write': 0, 'output': 0}}) is None


# ── settings ─────────────────────────────────────────────────────────────────

def test_a_fresh_install_is_off_and_names_no_vault_entry(world):
    assert budget.load_settings() == {'enabled': False, 'cap_usd': 25.0, 'secret_name': '',
                                      'max_runs': 2, 'prices': {}}
    assert world.reserve().code == 'off'
    assert not budget.settings_path().exists() and not budget.ledger_path().exists()


@pytest.mark.parametrize('change', [
    {'cap_usd': 26}, {'max_runs': 3}, {'secret_name': 'other'},
    {'prices': {MODEL: {'input': 1, 'cached': 1, 'write': 1, 'output': 1}}}])
def test_a_change_that_can_spend_more_needs_the_passcode(world, change):
    world.enable()
    with pytest.raises(PermissionError):
        budget.save_settings(change, confirmed=False)
    assert budget.save_settings(change, confirmed=True)[next(iter(change))] == change[next(iter(change))]


def test_turning_on_needs_the_passcode_turning_off_and_lowering_do_not(world):
    with pytest.raises(PermissionError):
        budget.save_settings({'enabled': True}, confirmed=False)
    world.enable()
    budget.save_settings({'cap_usd': 5, 'max_runs': 1}, confirmed=False)
    budget.save_settings({'enabled': False}, confirmed=False)
    assert world.reserve().code == 'off'


@pytest.mark.parametrize('raw', [
    b'\0' * 200, b'', b'[]', b'{"enabled": "yes"}', b'{"cap_usd": NaN}', b'{"cap_usd": -1}',
    b'{"cap_usd": true}', b'{"max_runs": 0}', b'{"surprise": 1}'])
def test_a_damaged_settings_file_refuses_and_is_never_taken_for_defaults(world, raw):
    world.enable()
    budget.settings_path().write_bytes(raw)
    assert world.reserve().code == 'unreadable'
    with pytest.raises(PermissionError):
        budget.save_settings({'enabled': False}, confirmed=False)


# ── the gate ─────────────────────────────────────────────────────────────────

def test_each_refusal_names_its_own_cause(world):
    world.enable(secret_name='')
    assert world.reserve().code == 'key_missing'
    world.enable()
    assert world.reserve(model='gpt-9').code == 'unpriced'
    assert world.reserve(model='').code == 'unpriced'
    assert world.reserve(resets_at=None).code == 'window_unknown'
    assert world.reserve(resets_at=(world.now() + timedelta(days=30)).isoformat()).code == 'window_unknown'
    assert world.reserve(resets_at=(world.now() - timedelta(minutes=1)).isoformat()).code == 'window_unknown'
    assert world.ledger()['runs'] == {}


def test_the_cap_refusal_gives_spend_cap_and_reset_and_notifies_once_per_window(world):
    world.enable(cap_usd=2)
    world.spend(1.5)
    for _ in range(3):
        refusal = world.reserve()
        assert refusal.code == 'cap'
        assert '$1.50 of $2.00' in refusal.message and 'resets' in refusal.message
    assert len(world.notices) == 1


def test_money_held_by_a_running_run_is_not_offered_twice(world):
    world.enable(cap_usd=SOL_RESERVE * 1.5)
    assert isinstance(world.reserve(), budget.Reservation)
    refusal = world.reserve()
    assert refusal.code == 'cap_held'
    assert not world.notices, 'the cap is not reached, only held'


def test_live_spend_and_reserve_of_a_running_run_both_count(world):
    world.enable(cap_usd=SOL_RESERVE * 2 + 0.5, max_runs=10)
    held = world.reserve()
    assert budget.report_live(held.run_id, 0.6) == pytest.approx(SOL_RESERVE * 2 - 0.1)
    assert world.reserve().code == 'cap_held'


def test_ten_starts_at_once_against_headroom_for_one(world):
    world.enable(cap_usd=SOL_RESERVE * 1.9, max_runs=10)
    barrier, got = threading.Barrier(10), []

    def go():
        barrier.wait()
        got.append(world.reserve())
    threads = [threading.Thread(target=go) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(isinstance(r, budget.Reservation) for r in got) == 1
    assert {r.code for r in got if isinstance(r, budget.Refusal)} == {'cap_held'}
    assert len(world.ledger()['runs']) == 1


def test_starts_from_separate_processes_share_one_lock(world):
    world.enable(cap_usd=SOL_RESERVE * 1.9, max_runs=10)
    code = ('import sys; from datetime import timedelta; from mc import codex_key_budget as b;'
            'b.wire(sys.argv[1]);'
            f'r = b.reserve(session_id="s", model="{MODEL}", secret_version="v1", baseline={{}},'
            'resets_at=(b.now() + timedelta(days=3)).isoformat());'
            'print(type(r).__name__)')
    procs = [subprocess.Popen([sys.executable, '-c', code, str(world.data)], text=True,
                              stdout=subprocess.PIPE, cwd=Path(__file__).parent.parent)
             for _ in range(5)]
    said = [p.communicate(timeout=60)[0].split()[-1] for p in procs]
    assert sorted(said) == ['Refusal'] * 4 + ['Reservation']


def test_no_more_than_max_runs_at_once(world):
    world.enable()
    assert all(isinstance(world.reserve(), budget.Reservation) for _ in range(2))
    assert world.reserve().code == 'busy'


def test_a_dry_run_holds_nothing(world):
    world.enable()
    before = budget.ledger_path().read_bytes()
    assert isinstance(world.reserve(dry_run=True), budget.Reservation)
    assert budget.ledger_path().read_bytes() == before


# ── the window ───────────────────────────────────────────────────────────────

def test_an_early_or_drifting_reset_never_refills_the_cap(world):
    world.enable()
    world.spend(5)
    first = world.ledger()['window']
    for shift in (timedelta(seconds=9), timedelta(days=4), timedelta(days=-2)):
        reset = (world.now() + timedelta(days=3) + shift).isoformat()
        held = world.reserve(resets_at=reset)
        assert held.window_id == first['id']
        budget.release(held.run_id)
    assert world.spent() == 5


def test_a_new_window_opens_only_after_the_stored_reset_has_passed(world):
    world.enable()
    world.spend(5)
    first = world.ledger()['window']['id']
    world.offset = timedelta(days=3, minutes=1)
    held = world.reserve(resets_at=(world.now() + timedelta(hours=1)).isoformat())
    assert held.window_id == first, 'a reset a little later is the same window drifting'
    budget.release(held.run_id)
    world.offset = timedelta(days=3, hours=2)
    held = world.reserve(resets_at=(world.now() + timedelta(days=7)).isoformat())
    assert held.window_id != first
    assert world.spent() == 0 and world.ledger()['closed'][0]['spent_usd'] == 5


def test_a_run_that_ends_after_the_reset_is_booked_in_its_own_window(world):
    world.enable()
    old = world.reserve()
    world.offset = timedelta(days=4)
    world.reserve(resets_at=(world.now() + timedelta(days=7)).isoformat())
    budget.attach(old.run_id, pid=1)
    budget.settle(old.run_id, 2.0, how='test')
    assert world.spent() == 0 and world.ledger()['closed'][0]['spent_usd'] == 2.0


# ── the ledger ───────────────────────────────────────────────────────────────

def test_settling_twice_books_once(world):
    world.enable()
    held = world.reserve()
    budget.attach(held.run_id, pid=1)
    assert budget.settle(held.run_id, 1.25, how='test') == 1.25
    assert budget.settle(held.run_id, 1.25, how='test') is None
    assert world.spent() == 1.25 and world.ledger()['runs'] == {}


def test_a_run_is_never_booked_below_the_live_figure(world):
    world.enable()
    held = world.reserve()
    budget.report_live(held.run_id, 3.0)
    assert budget.settle(held.run_id, 1.0, how='test') == 3.0


@pytest.mark.parametrize('damage', [b'\0' * 4096, b'', b'{', b'{"version": 1}',
                                    b'{"version":1,"window":null,"closed":[],"runs":{"a":{}},"entries":[]}'])
def test_no_writer_touches_a_damaged_ledger(world, damage):
    world.enable()
    held = world.reserve()
    budget.ledger_path().write_bytes(damage)
    assert world.reserve().code == 'unreadable'
    for write in (lambda: budget.attach(held.run_id, pid=5),
                  lambda: budget.report_live(held.run_id, 1.0),
                  lambda: budget.release(held.run_id),
                  lambda: budget.settle(held.run_id, 1.0, how='test'),
                  budget.clear_halt, budget.claim_cap_notice):
        with pytest.raises(budget.Unreadable):
            write()
    budget.halt('key_rejected', secret_name='a', secret_version='b')
    budget.save_settings({'cap_usd': 90}, confirmed=True)
    assert budget.ledger_path().read_bytes() == damage
    assert budget.status()['state'] == 'unreadable'


def test_a_missing_ledger_refuses_while_the_feature_is_on(world):
    world.enable()
    world.spend(5)
    budget.ledger_path().unlink()
    assert world.reserve().code == 'unreadable'
    assert not budget.ledger_path().exists(), 'an empty record would be a fresh allowance'
    budget.save_settings({'cap_usd': 3}, confirmed=False)
    assert not budget.ledger_path().exists()


@pytest.mark.parametrize('change', [
    {'cap_usd': 30}, {'enabled': True}, {'secret_name': 'other'}, {'max_runs': 3}])
def test_no_save_replaces_a_missing_record_not_even_a_confirmed_one(world, change):
    world.enable()
    world.spend(5)
    budget.ledger_path().unlink()
    for _ in range(2):
        budget.save_settings(change, confirmed=True)
        assert not budget.ledger_path().exists()
        assert world.reserve().code == 'unreadable'
    budget.save_settings({'enabled': False}, confirmed=False)
    assert budget.status()['can_restart_count'] is True
    assert budget.session_cost('s') is None, 'unknown, not nothing'
    budget.save_settings({'enabled': True}, confirmed=True)
    assert world.reserve().code == 'unreadable'
    assert budget.status()['state'] == 'unreadable'


def test_a_missing_record_stays_missing_when_the_settings_are_damaged_too(world):
    world.enable()
    budget.ledger_path().unlink()
    budget.settings_path().write_bytes(b'\0' * 50)
    budget.save_settings({'enabled': True, 'secret_name': 'openai-codex'}, confirmed=True)
    assert not budget.ledger_path().exists() and world.reserve().code == 'unreadable'


@pytest.mark.parametrize('damage', [None, b'\0' * 4096, b'{"version": 1}'])
def test_the_count_is_restarted_only_on_purpose_and_the_damaged_file_is_kept(world, damage):
    world.enable()
    world.spend(5)
    if damage is None:
        budget.ledger_path().unlink()
    else:
        budget.ledger_path().write_bytes(damage)
    before = sorted(p.name for p in world.data.iterdir())
    with pytest.raises(PermissionError):
        budget.restart_count(confirmed=False)
    assert sorted(p.name for p in world.data.iterdir()) == before
    said, kept = budget.restart_count(confirmed=True)
    assert 'no longer counted' in said and '$25.00' in said
    if damage is None:
        assert kept == ''
    else:
        assert kept in said and (world.data / kept).read_bytes() == damage
    assert budget.status()['state'] == 'ready' and budget.status()['can_restart_count'] is False
    assert isinstance(world.reserve(), budget.Reservation)


def test_a_record_that_is_in_order_cannot_be_restarted(world):
    with pytest.raises(ValueError):
        budget.restart_count(confirmed=True)        # never started
    assert not budget.ledger_path().exists()
    world.enable()
    world.spend(5)
    before = budget.ledger_path().read_bytes()
    with pytest.raises(ValueError):
        budget.restart_count(confirmed=True)
    assert budget.ledger_path().read_bytes() == before


def test_a_record_that_cannot_be_opened_is_not_called_damaged(world, monkeypatch):
    world.enable()
    world.spend(5)
    before = budget.ledger_path().read_bytes()
    read = budget.read_text_with_retry

    def held(path, *a, **k):
        if path == budget.ledger_path():
            raise PermissionError('in use')
        return read(path, *a, **k)
    monkeypatch.setattr(budget, 'read_text_with_retry', held)
    with pytest.raises(OSError):
        budget.restart_count(confirmed=True)
    assert budget.ledger_path().read_bytes() == before
    assert [p.name for p in world.data.iterdir() if 'damaged' in p.name] == []


# ── notices ──────────────────────────────────────────────────────────────────

def test_no_notice_is_sent_while_the_record_is_locked(world, monkeypatch):
    """Sending can take seconds; every start and every meter waits on this lock."""
    world.enable(cap_usd=1)
    sent = []

    def send(title, body):
        free = threading.Event()

        def take():
            with budget.transaction(budget.ledger_path()):
                free.set()
        threading.Thread(target=take, daemon=True).start()
        sent.append((title, free.wait(3)))
    monkeypatch.setattr(budget, '_notifier', send)
    world.spend(0.5)
    assert world.reserve().code == 'cap'
    budget.halt('key_rejected', secret_name='openai-codex', secret_version='v1')
    budget.clear_halt()
    with budget._change() as led:
        led['window']['cap_notified'] = False
    budget.notify_cap('stopped')
    assert [free for _, free in sent] == [True] * 3


# ── the halt ─────────────────────────────────────────────────────────────────

def test_a_halt_holds_until_a_person_or_a_new_key_clears_it(world):
    world.enable()
    budget.halt('key_rejected', secret_name='openai-codex', secret_version='v1')
    budget.halt('key_rejected', secret_name='openai-codex', secret_version='v1')
    assert len(world.notices) == 1
    assert world.reserve().code == 'halted_key_rejected'
    budget.save_settings({'cap_usd': 3}, confirmed=False)
    assert world.reserve().code == 'halted_key_rejected', 'no passcode was entered'
    assert isinstance(world.reserve(secret_version='v2'), budget.Reservation)

    budget.halt('balance_empty', secret_name='openai-codex', secret_version='v2')
    assert budget.clear_halt() is True
    assert isinstance(world.reserve(secret_version='v2'), budget.Reservation)

    budget.halt('balance_empty', secret_name='openai-codex', secret_version='v2')
    budget.save_settings({'cap_usd': 3}, confirmed=True)
    assert world.ledger().get('halt') is None


def test_status_never_carries_more_than_the_entry_name(world):
    world.enable()
    st = budget.status()
    assert st['state'] == 'ready' and st['settings']['secret_name'] == 'openai-codex'
    assert "not OpenAI's bill" in st['cost_basis']
    assert st['worst_case_overshoot_usd'][MODEL] == pytest.approx(
        2 * prices.overshoot_usd(prices.PRICES[MODEL]))
    json.dumps(st)
