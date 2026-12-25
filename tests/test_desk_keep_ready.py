"""Keep 7 days of posts ready (MC-1301 unit 4).

Pinned, in the order it would cost to lose them:

  * only a person turns it on or raises the limit: agents and unattended callers
    are refused, a raise needs the passcode, and no campaign PATCH writes it;
  * a drafting run is one TOOL-FREE model call, and all it can change is: new
    dated text posts in that campaign, in To review;
  * it does not start for any reason on the "do not start" list, never twice at
    once, never catches up, and a failed or empty run is not retried in a loop.

No test starts a real agent or reaches a network (`_no_network` from the shared
desk world); the model seam is replaced.
"""
import json
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest

from mc import agent_runtime
from mc import desk as _desk
from mc import desk_keep_ready as kr
from mc import desk_keep_ready_draft as draft
from mc import desk_keep_ready_notice as notice
from mc import desk_keep_ready_runway as runway
from mc import desk_pieces as _pieces
from mc import health_notice
from mc.blueprints import desk_keep_ready_routes as routes
from test_desk_tick import (  # noqa: F401
    CID, NOW, PROJECTS, _no_network, campaign, edit_store, enable_autopilot, version, world)
from tests.desk_approval_shown import shown  # noqa: F401

URL = f'/api/desk/campaigns/{CID}/keep-ready'
ORIGIN = {'Origin': 'http://localhost:5199'}
ENGINE = SimpleNamespace(provider='claude', model='')
AGENT = {'name': 'writer', 'body': 'You write plainly.'}


def answers(n=10, **patch):
    return json.dumps({'posts': [{'slot': i, 'title': f'Post {i}', 'body': f'Drafted post number {i}.', **patch}
                                 for i in range(1, n + 1)]})


class Model:
    """The model seam: records each call; `reply` is text, an exception or a function."""

    def __init__(self):
        self.calls, self.reply = [], answers()

    def __call__(self, provider, **kw):
        self.calls.append(kw)
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply() if callable(self.reply) else self.reply


@pytest.fixture
def model(world, monkeypatch):
    seam = Model()
    monkeypatch.setattr(draft, '_call_model', seam)
    monkeypatch.setattr(kr, 'engine_for', lambda project, camp: (AGENT, ENGINE, ''))
    monkeypatch.setattr(kr, '_spawn', lambda fn: fn())
    monkeypatch.setattr(kr, '_active', {})
    return seam


@pytest.fixture
def held_runs(monkeypatch):
    """Runs are claimed but not executed until the test calls them."""
    jobs = []
    monkeypatch.setattr(kr, '_spawn', jobs.append)
    return jobs


def turn_on(runs=3, cid=CID):
    kr.set_settings(cid, True, runs, raising_allowed=True)


def local_day(offset):
    """The date `offset` days from today in the install timezone, as stored plans mean it."""
    return (NOW.astimezone(runway._zone()) + timedelta(days=offset)).date()


def check(now=NOW):
    kr.check(lambda: PROJECTS, now=now)


def camp():
    return kr.campaign_record(CID)


def runs():
    return kr.settings_of(camp())['runs']


def drafted():
    with _desk._store_lock:
        store = _desk._read_store()
    return [p for p in store.get('pieces', {}).values()
            if (p.get('source') or {}).get('kind') == 'keep_ready']


def whole_store():
    with _desk._store_lock:
        return json.loads(json.dumps(_desk._read_store()))


def days_ready(now=NOW):
    with _desk._store_lock:
        store = _desk._read_store()
    return kr.layout(store, store['campaigns'][CID], now)['days_ready']


def dated(world, piece, day, *, state=None, account='ch-x', body=None):
    p, v = version(world, piece=piece, vid=f'v-{piece}', account=account, body=body or f'Already there: {piece}.')
    _pieces.update_version(p, v, {'scheduled_at': (NOW + timedelta(days=day)).isoformat()})
    if state:
        edit_store(lambda s: s['pieces'][p]['versions'][0].update(state=state))
    return p, v


# -- the runway count ---------------------------------------------------------------

@pytest.mark.parametrize('per_week,gap_h,days,want', [
    (7, 0, [1, 2, 3, 4, 5, 6, 7], 7),
    (7, 0, [1, 2, 3, 5, 6, 7], 3),          # a hole the cadence could fill ends the count
    (3, 0, [2, 4, 6], 6),
    (3, 0, [2], 2),
    (1, 0, [7], 7),                          # a day-1 post would be a second one in 7 days
    (1, 0, [8], 0),                          # a post could still go on day 1
    (7, 72, [1, 4, 7], 7),                   # the minimum gap leaves no room in between
    (7, 0, [], 0),
])
def test_days_ready(per_week, gap_h, days, want):
    assert runway.Calendar(per_week, gap_h, NOW).days_ready(days) == want


@pytest.mark.parametrize('how,counts', [
    ('needs_review', True), ('drafting', True), ('approved', True), ('scheduled', True),
    ('skipped', False), ('archived', False), ('failed', False), ('deleted', False),
    ('piece_archived', False), ('past', False), ('other_campaign', False),
])
def test_which_posts_count(world, how, counts):
    campaign(world, per_week=7)
    p, v = dated(world, 'p1', -1 if how == 'past' else 1)
    if how == 'deleted':
        edit_store(lambda s: s['pieces'][p]['versions'][0].update(deleted={'at': NOW.isoformat()}))
    elif how == 'piece_archived':
        edit_store(lambda s: s['pieces'][p].update(archive={'at': NOW.isoformat()}))
    elif how == 'other_campaign':
        edit_store(lambda s: s['pieces'][p].update(campaign_id='camp-other'))
    elif how != 'past':
        edit_store(lambda s: s['pieces'][p]['versions'][0].update(state=how))
    assert days_ready() == (1 if counts else 0)


def test_the_line_counts_posts_not_filled_days(world):
    """Three posts after an open tomorrow: the week is not filled, but the line says three."""
    campaign(world, per_week=7)
    for day in (2, 3, 4, 9):
        dated(world, f'p{day}', day)
    said = kr.status(CID, PROJECTS[0], now=NOW)
    assert (said['days_ready'], said['dated']) == (0, 3)
    assert said['line'] == 'Off. 3 posts dated in the next 7 days.'


# -- a run --------------------------------------------------------------------------

def test_run_fills_the_week_with_dated_posts_in_review(world, model):
    campaign(world, per_week=7, post_cap=30, accounts=('ch-x', 'ch-li'))
    turn_on(3)
    check()
    assert len(model.calls) == 1
    asked = json.loads(model.calls[0]['stdin_text'])['slots']
    assert len(asked) == draft.MAX_POSTS == 10               # 7 days plus a weekly limit's gap
    posts = drafted()
    versions = [p['versions'][0] for p in posts]
    assert len(posts) == 10 and {v['state'] for v in versions} == {'needs_review'}
    assert all(v['approved'] is None and not v.get('autopilot_review') for v in versions)
    assert sorted(v['scheduled_at'] for v in versions) == sorted(s['at'] if 'at' in s else s['scheduled_at']
                                                                 for s in asked)
    assert {v['account_id'] for v in versions} == {'ch-x', 'ch-li'}
    assert [(r['status'], r['posts']) for r in runs()] == [('drafted', 10)]
    assert days_ready() == 10
    check()
    assert len(model.calls) == 1                             # full: nothing to do


def test_the_only_thing_a_run_may_change(world, model):
    """What one drafting run is allowed to do. A model that asks for more, in any
    field it likes, gets text posts in To review and nothing else."""
    campaign(world)
    turn_on()
    model.reply = json.dumps({
        'posts': [{'slot': 1, 'title': 'Hi', 'body': 'A plain post.', 'state': 'approved',
                   'approved': {'by': 'human'}, 'account_id': 'ch-li', 'scheduled_at': '2001-01-01T00:00:00Z',
                   'campaign_id': 'camp-other', 'assets': [{'path': 'x.png'}]}],
        'campaign': {'state': 'draft', 'keep_ready': {'runs_per_week': 99}},
        'approve': True, 'publish': True, 'budget': 1000})
    before = whole_store()
    check()
    after = whole_store()
    new = [p for k, p in after['pieces'].items() if k not in before.get('pieces', {})]
    assert len(new) == 1
    ver = new[0]['versions'][0]
    assert (ver['account_id'], ver['state'], ver['approved']) == ('ch-x', 'needs_review', None)
    assert new[0]['campaign_id'] == CID and new[0]['assets'] == []
    assert ver['scheduled_at'] > NOW.isoformat()
    for store in (before, after):
        record = store['campaigns'][CID]
        record.pop('updated_at', None)
        record['keep_ready'].pop('runs')
    for store in (before, after):   # seeded into the file by any first Desk write
        store.pop('platforms'), store.pop('platforms_seeded')
    after.pop('pieces')
    before.pop('pieces', None)
    assert after == before                                   # limits, grant, accounts, ledger: untouched
    assert world.wire.posts == [] and world.vault.reads == []


def test_the_model_call_has_no_tools(world, monkeypatch):
    seen = {}
    monkeypatch.setattr(agent_runtime, 'run_text_transform',
                        lambda provider, **kw: seen.update(kw, provider=provider) or '{"posts": []}')
    draft._call_model('claude', prompt='p', system_prompt='s', model='', effort='', stdin_text='{}')
    assert seen['provider'] == 'claude' and seen['stdin_text'] == '{}'
    from mc import desk_research
    monkeypatch.setattr(desk_research, 'run', lambda *a, **k: pytest.fail('the research runner has tools'))
    draft._call_model('claude', prompt='p', system_prompt='s', model='', effort='', stdin_text='{}')


def test_unusable_answers_are_dropped(world, model):
    campaign(world)
    turn_on()
    dated(world, 'old', 9, body='We already said this.')
    model.reply = json.dumps({'posts': [
        {'slot': 1, 'body': 'x' * 281}, {'slot': 2, 'body': 'Read https://example.com now'},
        {'slot': 3, 'body': '   '}, {'slot': 4, 'body': 'we  already said THIS.'},
        {'slot': 99, 'body': 'No such slot.'}, {'slot': True, 'body': 'Not a number.'},
        {'slot': 5, 'body': 'The one good one.'}, {'slot': 5, 'body': 'A second for the same slot.'},
        {'slot': 6, 'body': 'The one good one.'}, 'junk']})
    check()
    assert [p['body'] for p in drafted()] == ['The one good one.']


def test_under_an_autopilot_grant_the_drafts_will_send(world, model):
    campaign(world)
    enable_autopilot()
    turn_on()
    check()
    from mc import desk_autopilot_preview as preview
    rows = {r['version_id']: r for r in preview.review(now=NOW)['versions']}
    ids = [p['versions'][0]['id'] for p in drafted()]
    assert ids and {rows[i]['status'] for i in ids} == {'will_send'}
    assert world.wire.posts == []


# -- do not start -------------------------------------------------------------------

def code():
    return kr.status(CID, PROJECTS[0], now=NOW)['code']


@pytest.mark.parametrize('case,want', [
    ('off', 'off'), ('draft', 'draft'), ('held', 'held'), ('ended', 'ended'), ('end_date', 'end_date'),
    ('post_cap', 'post_cap'), ('full', 'full'), ('no_account', 'no_account'),
    ('end_today', 'end_date'), ('weekly_limit', 'weekly_limit'),
])
def test_do_not_start(world, model, case, want):
    campaign(world, per_week=7, start=case != 'draft',
             accounts=('ch-blog',) if case == 'no_account' else ('ch-x',),
             post_cap=2 if case == 'post_cap' else 30)
    if case != 'off':
        turn_on(1)
    if case == 'held':
        edit_store(lambda s: s['campaigns'][CID].update(state='paused'))
    elif case in ('ended', 'end_today', 'end_date'):
        day = {'ended': -2, 'end_today': 0, 'end_date': 0}[case]
        edit_store(lambda s: s['campaigns'][CID]['plan'].update(
            end={'date': local_day(day).isoformat()}))
    elif case == 'post_cap':
        dated(world, 'a', 1), dated(world, 'b', 2)
    elif case == 'full':
        for day in range(1, 8):
            dated(world, f'p{day}', day)
    elif case == 'weekly_limit':
        edit_store(lambda s: s['campaigns'][CID]['keep_ready'].update(
            runs=[{'id': 'kr-old', 'at': (NOW - timedelta(days=2)).isoformat(), 'status': 'drafted', 'posts': 1}]))
    check()
    assert model.calls == [] and drafted() == []
    # The publisher ends a plan on its date's UTC day, so near midnight 'today' reads as ended.
    assert code() in ((want, 'ended') if case.startswith('end') else (want,))


def test_a_deleted_campaign_is_not_drafted_for(world, model):
    campaign(world)
    turn_on()
    assert world.client.delete(f'/api/desk/campaigns/{CID}', headers=ORIGIN).status_code in (200, 204)
    check()
    assert model.calls == []


def test_the_post_cap_counts_what_is_already_waiting(world, model):
    campaign(world, per_week=7, post_cap=3)
    turn_on()
    dated(world, 'a', 1)
    check()
    assert len(json.loads(model.calls[0]['stdin_text'])['slots']) == 2
    assert len(drafted()) == 2


def test_slots_stop_at_the_end_date(world, model):
    campaign(world, per_week=7, post_cap=None, end_date=local_day(3).isoformat())
    turn_on()
    check()
    assert len(drafted()) <= 3 and drafted()


def test_no_slot_is_dated_after_the_publisher_calls_the_plan_ended(world, model, monkeypatch):
    end = local_day(3)
    campaign(world, per_week=7, post_cap=None, end_date=end.isoformat())
    turn_on()
    monkeypatch.setattr(runway, 'DEFAULT_TIME', runway.time(23, 59))
    check()
    from mc import desk_campaign_hold as hold
    assert drafted()
    for piece in drafted():
        at = runway.when(piece['versions'][0]['scheduled_at'])
        assert hold.plan_end_passed(camp(), at) is None


@pytest.mark.parametrize('unavailable,used,tool_free,want', [
    ('claude: allowance exhausted', None, True, 'allowance'),
    ('', 85.0, True, 'allowance'),
    ('', 40.0, True, None),
    ('', None, True, None),
    ('', None, False, 'engine'),
])
def test_engine_reasons(world, monkeypatch, unavailable, used, tool_free, want):
    from mc import desk_campaign_engine
    monkeypatch.setattr(kr, 'drafting_agent_ref', lambda p, c: 'global:writer')
    monkeypatch.setattr(kr._story, '_agent', lambda ref, p: AGENT)
    monkeypatch.setattr(kr._story, '_resolve_engine', lambda p, r: ENGINE)
    monkeypatch.setattr(desk_campaign_engine, 'availability_error', lambda p, m='': unavailable)
    monkeypatch.setattr(kr, '_weekly_usage', lambda p: used)
    monkeypatch.setattr(agent_runtime, 'get_runtime',
                        lambda p: SimpleNamespace(tool_free_transform_enforced=tool_free))
    got = kr.engine_for(PROJECTS[0], {})
    assert (got[1] if got[0] is None else None) == want


def test_no_agent_picked_is_said(world, monkeypatch):
    campaign(world)
    turn_on()
    monkeypatch.setattr(kr, 'drafting_agent_ref', lambda p, c: None)
    assert code() == 'no_agent' and 'Not drafting: no Desk agent' in kr.status(CID, PROJECTS[0], now=NOW)['line']


# -- one at a time, restarts, limits -------------------------------------------------

def test_one_run_at_a_time(world, model, held_runs):
    campaign(world)
    turn_on()
    check()
    check()
    assert len(held_runs) == 1 and [r['status'] for r in runs()] == ['running']
    assert code() == 'drafting' and 'Drafting now.' in kr.status(CID, PROJECTS[0], now=NOW)['line']


def test_two_ticks_at_once_start_one_run(world, model, held_runs, monkeypatch):
    campaign(world)
    turn_on()
    gate = threading.Barrier(2)

    def slow_engine(project, c):
        try:
            gate.wait(timeout=0.3)          # held open: a second pass must not get this far
        except threading.BrokenBarrierError:
            pass
        return AGENT, ENGINE, ''
    monkeypatch.setattr(kr, 'engine_for', slow_engine)
    ticks = [threading.Thread(target=check) for _ in range(2)]
    [t.start() for t in ticks]
    [t.join(10) for t in ticks]
    assert len(held_runs) == 1 and len(runs()) == 1


def test_restart_mid_run_closes_it_and_does_not_pile_up(world, model, held_runs):
    campaign(world, per_week=7, post_cap=60)
    turn_on(7)
    check()
    kr._active.clear()                       # the process that was drafting is gone
    check()
    assert [r['status'] for r in runs()] == ['interrupted'] and len(held_runs) == 1
    check(NOW + timedelta(days=30))          # a month of downtime: one run, not thirty
    check(NOW + timedelta(days=30))
    assert len(held_runs) == 2


def test_weekly_limit(world, model):
    campaign(world, per_week=7, post_cap=60)
    turn_on(1)
    model.reply = answers(1)                 # one post: the week is still short
    check()
    check(NOW + timedelta(hours=2))
    assert len(model.calls) == 1 and code() == 'weekly_limit'
    line = kr.status(CID, PROJECTS[0], now=NOW)['line']
    assert '0 of 1 runs left this week.' in line and 'run limit is used (1 of 1)' in line
    model.reply = json.dumps({'posts': [{'slot': 1, 'body': 'The next week.'}]})
    check(NOW + timedelta(days=8))
    assert len(model.calls) == 2


@pytest.mark.parametrize('reply,status,words', [
    (RuntimeError('the engine broke'), 'failed', 'failed (the engine broke).'),
    ('{"posts": []}', 'empty', 'no usable post came back.'),
    ('not json at all', 'empty', 'no usable post came back.'),
])
def test_failed_and_empty_runs_count_and_are_not_retried(world, model, reply, status, words):
    campaign(world)
    turn_on(3)
    model.reply = reply
    check()
    for minutes in (1, 5, 600):
        check(NOW + timedelta(minutes=minutes))
    assert len(model.calls) == 1 and [r['status'] for r in runs()] == [status] and drafted() == []
    said = kr.status(CID, PROJECTS[0], now=NOW)
    assert words in said['line'] and said['runs_used'] == 1 and said['code'] == 'retry_wait'
    check(NOW + timedelta(hours=25))
    assert len(model.calls) == 2


@pytest.mark.parametrize('change,why', [
    (lambda: kr.set_settings(CID, False, 3, raising_allowed=False), 'switched off'),
    (lambda: edit_store(lambda s: s['campaigns'][CID].update(state='paused')), 'campaign stopped'),
    (lambda: edit_store(lambda s: s['campaigns'].pop(CID)), 'deleted'),
])
def test_stopped_mid_run_saves_nothing(world, model, change, why):
    campaign(world)
    turn_on()

    def reply():
        change()
        return answers()
    model.reply = reply
    check()
    assert drafted() == []
    if camp() is not None:
        assert runs()[-1]['status'] == 'stopped' and why in runs()[-1]['error']
    assert kr._active == {}


def test_a_day_filled_while_drafting_is_not_doubled(world, model):
    campaign(world, per_week=7, post_cap=30)
    turn_on()

    def reply():
        dated(world, 'hand', 2)
        return answers()
    model.reply = reply
    check()
    days = [runway.when(p['versions'][0]['scheduled_at']).astimezone(runway._zone()).date()
            for p in drafted()]
    assert local_day(2) not in days and len(days) == len(set(days)) == 9


# -- who may turn it on --------------------------------------------------------------

@pytest.fixture
def passcode(monkeypatch):
    monkeypatch.setattr(routes, '_require_human_passcode',
                        lambda data: None if data.get('passcode') == 'good' else ({'error': 'passcode'}, 403))


def post(world, headers=ORIGIN, **body):
    return world.client.post(URL, json=body, headers=headers)


def test_off_by_default(world):
    campaign(world)
    got = world.client.get(URL).get_json()
    assert got['enabled'] is False and got['runs_per_week'] == kr.DEFAULT_RUNS and got['line'].startswith('Off. ')


@pytest.mark.parametrize('who', ['agent', 'unattended', 'no_passcode', 'curl'])
def test_an_agent_cannot_turn_it_on(world, passcode, monkeypatch, who):
    campaign(world)
    headers = ORIGIN
    if who == 'agent':
        monkeypatch.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
    elif who == 'unattended':
        monkeypatch.setattr('mc.unattended.is_unattended_caller', lambda *a: True)
    elif who == 'curl':
        headers = {}
        monkeypatch.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
    r = post(world, headers, enabled=True, runs_per_week=3,
             **({} if who == 'no_passcode' else {'passcode': 'good'}))
    assert r.status_code == 403
    assert kr.settings_of(camp())['enabled'] is False


def test_person_turns_it_on_and_only_a_raise_needs_the_passcode(world, passcode, monkeypatch):
    campaign(world)
    assert post(world, enabled=True, runs_per_week=2, passcode='good').status_code == 200
    assert post(world, enabled=True, runs_per_week=5).status_code == 403         # raising
    assert post(world, enabled=True, runs_per_week=1).status_code == 200         # lowering
    assert post(world, enabled=False, runs_per_week=1).status_code == 200        # off
    assert post(world, enabled=True, runs_per_week=1).status_code == 403         # on again
    monkeypatch.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
    assert post(world, enabled=True, runs_per_week=7, passcode='good').status_code == 403
    for bad in ({'enabled': 'yes', 'runs_per_week': 2}, {'enabled': True, 'runs_per_week': 8},
                {'enabled': True, 'runs_per_week': 0}, {'enabled': True, 'runs_per_week': True}):
        monkeypatch.setattr('mc.project_safety_settings.is_agent_caller', lambda: False)
        assert post(world, passcode='good', **bad).status_code == 400
    assert kr.settings_of(camp())['enabled'] is False


def test_no_campaign_patch_writes_it(world):
    campaign(world)
    forged = {'keep_ready': {'enabled': True, 'runs_per_week': 7, 'by': 'human'}}
    for url in (f'/api/desk/campaigns/{CID}', f'/api/desk/campaigns/{CID}?shape=v1'):
        world.client.patch(url, json=forged, headers=ORIGIN)
    world.client.post('/api/desk/campaigns?shape=v1', headers=ORIGIN, json={
        'id': 'camp-2', 'state': 'draft', 'projectId': 'alpha', 'rules': {}, 'plan': {'title': 'U'}, **forged})
    assert kr.settings_of(camp())['enabled'] is False
    assert kr.settings_of(kr.campaign_record('camp-2'))['enabled'] is False


# -- the notice ----------------------------------------------------------------------

class FakePush:
    def __init__(self):
        self._notif_lock = threading.Lock()
        self.rows, self.pushed = [], []

    def _append_notification(self, **kw):
        self.rows.append(kw)
        return True

    def _notify_push(self, title, body, **kw):
        self.pushed.append((title, body))

    def _load_notifications(self):
        return list(self.rows)

    def _save_notifications(self, items):
        self.rows = list(items)


@pytest.fixture
def push(world):
    p = FakePush()
    health_notice.wire(world.tmp / 'health_alarms.json', p)
    yield p
    health_notice.wire(world.tmp / 'unused.json', None)


def test_notice_once_and_cleared_when_approved(world, push):
    campaign(world, per_week=7, post_cap=30)
    turn_on()
    p, v = dated(world, 'a', 1)
    dated(world, 'b', 2)
    notice.check(NOW)
    notice.check(NOW + timedelta(minutes=5))
    assert len(push.rows) == 1 and len(push.pushed) == 1
    assert push.pushed[0] == ('Review posts for "T"',
                              '2 posts are waiting for review; approved posts cover 0 days.')
    assert push.rows[0]['url'] == '/?desk_post=v-a&from=runway&project=alpha'
    assert health_notice.active() == []
    push.rows.append({'url': '/?desk_post=v-a&project=alpha'})           # a due-post notice's row
    for name, day in (('a', 1), ('b', 2)):
        edit_store(lambda s, name=name: s['pieces'][name]['versions'][0].update(state='approved'))
    notice.check(NOW)
    assert health_notice.keys(notice.PREFIX) == []
    assert [r['url'] for r in push.rows] == ['/?desk_post=v-a&project=alpha']


@pytest.mark.parametrize('case', ['seven_days_released', 'only_past', 'nothing_waiting', 'paused'])
def test_no_notice(world, push, case):
    campaign(world, per_week=7, post_cap=30)
    turn_on()
    if case == 'only_past':
        dated(world, 'a', -1)                        # the due notice's business
    elif case == 'seven_days_released':
        for day in range(1, 8):
            dated(world, f'p{day}', day, state='approved')
        dated(world, 'w', 9)
    elif case == 'nothing_waiting':
        dated(world, 'a', 1, state='approved')
    else:
        dated(world, 'a', 1)
    if case == 'paused':
        edit_store(lambda s: s['campaigns'][CID].update(state='paused'))
    notice.check(NOW)
    assert push.rows == []


def test_the_notice_does_not_need_the_switch(world, push):
    campaign(world, per_week=7, post_cap=30)
    dated(world, 'a', 1)
    notice.check(NOW)
    assert len(push.rows) == 1


def test_autopilot_covered_posts_need_no_notice(world, model, push):
    campaign(world, per_week=5)
    enable_autopilot()
    turn_on()
    check()
    notice.check(NOW)
    assert drafted() and push.rows == []


def test_the_timer_runs_both_and_survives_a_failure(world, model, push, monkeypatch):
    campaign(world)
    turn_on()
    kr.tick(lambda: PROJECTS)
    kr._pass.join(10)
    assert drafted() and len(push.rows) == 1
    monkeypatch.setattr(kr, 'check', lambda *a: 1 / 0)
    kr.tick(lambda: PROJECTS)
    kr._pass.join(10)
    from mc import health_watch
    import inspect
    assert "'desk-keep-ready'" in inspect.getsource(health_watch.build_checks)
