"""A pull thread still accepts replies after its chat's native id is rebound.

Uses the pull receiver harness: real receiver, synthetic signed frames.
"""
import json

import pytest

from test_agent_mail_pull_receiver import TOKEN, digest, event, h  # noqa: F401  (fixture + helpers)
from mc import agent_mail_rollover as rollover, agent_mail_thread_seal as seal
from mc.agent_mail_ingress import IngressRefused

THASH = digest(TOKEN.encode())
NEW = 'native-rolled'


def snapshot(h):
    return h.rows('mail_continuations')[0]['snapshot']


def sealed(h):
    return h.rows('mail_pull_threads')[0]['continuation_digest']


def old_rebind(h, **changes):
    """What a rebind did before the fix: the snapshot moves, the seal does not."""
    bound = json.loads(snapshot(h))
    snap = {**bound, 'native_id': NEW, **changes}
    with h.store._tx() as db:
        # The harness stores its keys unsorted; the real binding seals MailWake.bind's encoding.
        db.execute('UPDATE mail_pull_threads SET continuation_digest=?', (seal.digest(seal.encode(bound)),))
        db.execute('UPDATE mail_continuations SET snapshot=?', (seal.encode(snap),))


def accepted(h):
    return h.receiver.receive(h.wire())['type'] == 'custody_ack'


def test_the_bug_a_snapshot_moved_without_its_seal_is_refused(h):
    old_rebind(h)
    with pytest.raises(IngressRefused, match='unknown_thread'):
        h.receiver.receive(h.wire())


def test_reply_is_accepted_after_a_rollover_rebind(h):
    assert rollover.rebind(h.store, 'project', 'session', 'codex', 'native', NEW) == 1
    assert json.loads(snapshot(h))['native_id'] == NEW
    assert accepted(h)


def test_reply_is_accepted_after_a_human_release_rebind(h):
    assert rollover.rebind_thread(h.store, THASH, 'project', 'session', 'codex', NEW)
    assert accepted(h)


def test_a_rebind_also_repairs_a_seal_left_behind_by_an_earlier_one(h):
    old_rebind(h)
    assert rollover.rebind(h.store, 'project', 'session', 'codex', {'native', NEW}, 'native-third') == 1
    assert accepted(h)


def test_heal_repairs_a_broken_thread_once(h):
    old_rebind(h)
    assert seal.heal(h.store, {'unrelated', 'native'}) == {'healed': 1, 'unproven': 0}
    assert seal.heal(h.store, {'native'}) == {'healed': 0, 'unproven': 0}
    assert accepted(h)


@pytest.mark.parametrize('changes,natives', [
    ({}, {'unrelated'}),                          # no id this machine ran explains it
    ({'permissions': 'widened'}, {'native'}),     # something besides the native id moved
    ({'session_id': 'other'}, {'native'}),
])
def test_heal_leaves_an_unexplained_seal_refused(h, changes, natives):
    old_rebind(h, **changes)
    before = sealed(h)
    assert seal.heal(h.store, natives) == {'healed': 0, 'unproven': 1}
    assert sealed(h) == before
    with pytest.raises(IngressRefused, match='unknown_thread'):
        h.receiver.receive(h.wire())


def test_rebind_does_not_bless_a_seal_that_never_covered_the_snapshot(h):
    with h.store._tx() as db:
        db.execute('UPDATE mail_pull_threads SET continuation_digest=?', ('f' * 64,))
    assert rollover.rebind(h.store, 'project', 'session', 'codex', 'native', NEW) == 1
    assert sealed(h) == 'f' * 64


def test_heal_once_retries_until_it_has_run(h, monkeypatch):
    calls = []

    def flaky(store):
        calls.append(store)
        if len(calls) == 1:
            raise OSError('store not ready')
    monkeypatch.setattr(seal, 'heal', flaky)
    once = seal.HealOnce()
    with pytest.raises(OSError):
        once(h.store)
    once(h.store)
    once(h.store)
    assert len(calls) == 2


def test_transcript_ids_reads_conversation_names(tmp_path):
    (tmp_path / 'proj').mkdir()
    (tmp_path / 'proj' / 'abc-1.jsonl').write_text('')
    (tmp_path / 'proj' / 'notes.txt').write_text('')
    assert seal.transcript_ids(tmp_path) == {'abc-1'}
