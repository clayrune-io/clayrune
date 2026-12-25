"""mc/desk_due_notice.py: one notice per post that needs the person (MC-1301 unit 2A)."""
import threading
from datetime import timedelta

import pytest

from mc import desk_due_notice as due
from mc import desk_pieces as _pieces
from mc import desk_tick as _tick
from mc import health_notice
from test_desk_tick import NOW, _accounts, campaign, edit_store, go, version, world  # noqa: F401

LATER = NOW + timedelta(days=2)


class FakePush:
    def __init__(self):
        self._notif_lock = threading.Lock()
        self.rows, self.pushed, self.fail = [], [], False

    def _append_notification(self, **kw):
        if self.fail:
            return False
        self.rows.append(kw)
        return True

    def _notify_push(self, title, body, **kw):
        self.pushed.append((title, body, kw.get('url')))

    def _load_notifications(self):
        return list(self.rows)

    def _save_notifications(self, items):
        self.rows = list(items)


@pytest.fixture
def push(world):
    p = FakePush()
    health_notice.wire(world.tmp / 'health_alarms.json', p)
    due.check(NOW)                         # first ever pass, nothing outstanding
    yield p
    health_notice.wire(world.tmp / 'unused.json', None)


def hand_post(world, *, piece='p1', vid='v1', at=LATER, account='ch-blog', cid='camp-t'):
    """An approved by-hand post dated `at`, not yet due."""
    p, v = version(world, account=account, piece=piece, vid=vid, cid=cid, body='SECRET BODY')
    _pieces.update_version(p, v, {'scheduled_at': at.isoformat()})
    _pieces.approve_version(p, v)
    return p, v


def falls_due(at=LATER):
    moment = at + timedelta(minutes=1)
    _tick.run_once(moment)
    due.check(moment)
    return moment


def test_told_once_when_due_and_not_before(world, push):
    campaign(world, accounts=('ch-blog',))
    hand_post(world)
    due.check(NOW)
    assert push.rows == [] and push.pushed == []

    moment = falls_due()
    due.check(moment + timedelta(minutes=5))
    assert len(push.rows) == 1 and len(push.pushed) == 1
    row = push.rows[0]
    assert row['title'] == 'Time to post on your website'
    assert row['url'] == '/?desk_post=v1&project=alpha' and row['project_id'] == 'alpha'
    assert push.pushed[0][2] == row['url']
    assert 'SECRET BODY' not in row['title'] + row['body']
    assert health_notice.active() == []          # a due post is not a server health alarm


def test_restart_does_not_tell_again(world, push):
    campaign(world, accounts=('ch-blog',))
    hand_post(world)
    moment = falls_due()
    again = FakePush()
    again.rows = list(push.rows)
    health_notice.wire(world.tmp / 'health_alarms.json', again)    # new process, same files
    due.check(moment + timedelta(hours=1))
    assert again.pushed == [] and len(again.rows) == 1


def _posted(p, v):
    _tick.report_posted(p, v)


def _skipped(p, v):
    _pieces.update_version(p, v, {'state': 'skipped'}, human=True, person=True)


def _rescheduled(p, v):
    _pieces.update_version(p, v, {'scheduled_at': (LATER + timedelta(days=3)).isoformat()},
                           human=True, person=True)


def _withdrawn(p, v):
    _pieces.update_version(p, v, {'state': 'needs_review'}, human=True, person=True)


def _deleted(p, v):
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(deleted={'at': NOW.isoformat()}))


def _piece_gone(p, v):
    edit_store(lambda s: s['pieces'].pop(p))


@pytest.mark.parametrize('ending', [_posted, _skipped, _rescheduled, _withdrawn, _deleted, _piece_gone])
def test_every_ending_takes_the_notice_down(world, push, ending):
    campaign(world, accounts=('ch-blog',))
    p, v = hand_post(world)
    moment = falls_due()
    assert len(push.rows) == 1
    ending(p, v)
    due.check(moment + timedelta(minutes=10))
    assert push.rows == [] and health_notice.keys(due.PREFIX) == []
    assert len(push.pushed) == 1


def test_rescheduled_post_is_told_again_when_due_again(world, push):
    campaign(world, accounts=('ch-blog',))
    p, v = hand_post(world)
    moment = falls_due()
    _rescheduled(p, v)
    due.check(moment)
    falls_due(LATER + timedelta(days=3))
    assert len(push.pushed) == 2 and len(push.rows) == 1


def test_first_pass_with_a_backlog_sends_one_summary(world):
    campaign(world, accounts=('ch-blog',))
    posts = [hand_post(world, piece=f'p{i}', vid=f'v{i}') for i in range(3)]
    _tick.run_once(LATER + timedelta(minutes=1))
    push = FakePush()
    health_notice.wire(world.tmp / 'health_alarms.json', push)
    try:
        push.fail = True
        due.check(LATER + timedelta(minutes=2))
        push.fail = False
        due.check(LATER + timedelta(minutes=3))
        due.check(LATER + timedelta(minutes=4))
        assert [r['title'] for r in push.rows] == ['3 posts are waiting for you']
        assert len(push.pushed) == 1 and push.rows[0]['url'] == '/?desk_post=all'

        hand_post(world, piece='p9', vid='v9', at=LATER + timedelta(days=1))
        falls_due(LATER + timedelta(days=1))
        assert len(push.pushed) == 2 and len(push.rows) == 2

        for p, v in posts:
            _tick.report_posted(p, v)
        due.check(LATER + timedelta(days=2))
        assert [r['url'] for r in push.rows] == ['/?desk_post=v9&project=alpha']
    finally:
        health_notice.wire(world.tmp / 'unused.json', None)


def test_one_already_overdue_post_is_told_by_name(world):
    campaign(world, accounts=('ch-blog',))
    hand_post(world)
    _tick.run_once(LATER + timedelta(minutes=1))
    push = FakePush()
    health_notice.wire(world.tmp / 'health_alarms.json', push)
    try:
        due.check(LATER + timedelta(minutes=2))
        assert [r['url'] for r in push.rows] == ['/?desk_post=v1&project=alpha']
    finally:
        health_notice.wire(world.tmp / 'unused.json', None)


def test_due_website_post_waiting_for_publish_now(world, push):
    edit_store(lambda s: s['accounts']['ch-blog'].update(account_kind='own_website', capability='direct'))
    campaign(world, accounts=('ch-blog',))
    p, v = version(world, account='ch-blog')
    _pieces.update_version(p, v, {'scheduled_at': LATER.isoformat()})
    due.check(NOW)
    assert push.rows == []
    due.check(LATER + timedelta(minutes=1))
    assert [r['title'] for r in push.rows] == ['A website post is waiting for you']
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(state='verified_published'))
    due.check(LATER + timedelta(minutes=2))
    assert push.rows == []


@pytest.mark.parametrize('state,title', [('failed', 'A post did not go out'), ('held', 'A post is on hold'),
                                         ('unknown_outcome', 'Check a post')])
def test_a_post_that_did_not_go_out(world, push, state, title):
    campaign(world)
    p, v = version(world)

    def stop(store):
        store['pieces'][p]['versions'][0].update(state=state, failure={'reason': 'x', 'at': NOW.isoformat()})

    edit_store(stop)
    due.check(NOW)
    due.check(NOW + timedelta(minutes=1))
    assert [r['title'] for r in push.rows] == [title] and len(push.pushed) == 1
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(state='verified_published', failure=None))
    due.check(NOW + timedelta(minutes=2))
    assert push.rows == []


def test_failed_then_held_replaces_the_notice(world, push):
    campaign(world)
    p, v = version(world)
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(state='failed', failure={'at': 'a'}))
    due.check(NOW)
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(state='held', failure={'at': 'b'}))
    due.check(NOW)
    assert [r['title'] for r in push.rows] == ['A post is on hold']


def test_edit_that_withdraws_an_overdue_approval_waits_before_telling(world, push):
    campaign(world, accounts=('ch-blog',))
    p, v = version(world, account='ch-blog')
    edit_store(lambda s: s['pieces'][p]['versions'][0].update(
        scheduled_at=(NOW - timedelta(hours=1)).isoformat(),
        failure={'reason': 'changed', 'at': NOW.isoformat(), 'code': 'changed_after_approval'}))
    due.check(NOW + timedelta(minutes=1))
    assert push.rows == []
    due.check(NOW + timedelta(minutes=10))
    assert [r['title'] for r in push.rows] == ['A post is waiting for you']


def test_unknown_service_and_long_title(world, push):
    campaign(world, accounts=('ch-blog',))

    def strange(store):
        store['accounts']['ch-blog']['platform'] = 'mastodon'
        store['pieces']['p1']['title'] = 'word ' * 60

    version(world, account='ch-blog', body='SECRET BODY')

    edit_store(strange)
    _pieces.update_version('p1', 'v1', {'scheduled_at': LATER.isoformat()})
    _pieces.approve_version('p1', 'v1')
    falls_due()
    due.check(LATER + timedelta(minutes=2))
    row = push.rows[0]
    assert row['title'] == 'Time to post on Mastodon'
    assert len(row['body']) < 130 and '…' in row['body']


def test_unreadable_store_keeps_the_notices(world, push):
    campaign(world, accounts=('ch-blog',))
    hand_post(world)
    moment = falls_due()
    (world.tmp / 'desk.json').write_bytes(b'\x00\x00')
    with pytest.raises(Exception):
        due.check(moment)
    assert len(push.rows) == 1 and len(health_notice.keys(due.PREFIX)) == 1
