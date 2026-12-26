"""Run the release gate with fake sends and compare its matcher with the Desk UI."""
import json
import subprocess
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from mc import desk, desk_autopilot_preview, desk_piece_lifecycle, desk_release_stamp, desk_tick
from mc import desk_pieces as pieces
from tests.desk_approval_shown import shown
from tests.test_desk_autopilot import ORIGIN, activate, configure, date_version, limits, queue
from tests.test_desk_tick import CID, NOW, _no_network, edit_store, stored, version, world  # noqa: F401


WARNING_JS = Path(__file__).resolve().parents[1] / 'static/js/desk-v1-already-posted.js'
FIND_IN_BROWSER = """
const fs = require('node:fs');
const {families, family} = JSON.parse(fs.readFileSync(0, 'utf8'));
global.window = {DeskV1Store: {live: () => true, state: () => ({families})}};
require(process.argv[1]);
const hit = window.DeskV1AlreadyPosted.find(family, family.versions[0]);
console.log(JSON.stringify(hit && [hit.version.id, hit.what, hit.sure]));
"""


def _sent(**fields):
    return {'id': 'sent', 'account_id': 'ch-x', 'state': 'verified_published',
            'body': 'Same text', **fields}


def _asset(kind, path):
    return {'id': 'asset', 'kind': kind, 'path': path}


FILM = _asset('video', 'feature.mp4')
PICTURE = _asset('image', 'shared.png')


@pytest.mark.parametrize(('prior', 'draft', 'assets', 'expected'), [
    pytest.param({'versions': [_sent()]}, {}, [], ['sent', 'text', True], id='verified'),
    pytest.param({'versions': [_sent(state='you_reported')]}, {}, [], ['sent', 'text', True],
                 id='reported'),
    *(pytest.param({'versions': [_sent(state=state)]}, {}, [], ['sent', 'text', False], id=state)
      for state in ('sending', 'submitted', 'unknown_outcome')),
    *(pytest.param({'versions': [_sent(state=state)]}, {}, [], None, id=state)
      for state in ('drafting', 'needs_review', 'scheduled', 'not_posted', 'failed', 'archived')),
    pytest.param({'versions': [_sent(deleted={'at': '2026-12-03'})]}, {}, [], None, id='deleted'),
    pytest.param({'versions': [_sent(id='draft')]}, {}, [], None, id='same-version'),
    pytest.param({'versions': [_sent(account_id='ch-y')]}, {}, [], None, id='other-account'),
    pytest.param({'versions': [_sent()]}, {'account_id': None}, [], None, id='no-account'),
    pytest.param({'archive': {'at': '2026-12-03'}, 'versions': [_sent()]}, {}, [],
                 ['sent', 'text', True], id='archived-piece'),
    pytest.param({'versions': [_sent(body='Edited', receipt={'body': ' Same text\n'})]}, {}, [],
                 ['sent', 'text', True], id='receipt-body-trimmed'),
    pytest.param({'versions': [_sent(receipt={'body': 'Different text'})]}, {}, [],
                 None, id='old-draft-text-loses-to-receipt'),
    pytest.param({'body': ' Same text ', 'versions': [_sent(body='', receipt={})]}, {}, [],
                 ['sent', 'text', True], id='piece-body-fallback'),
    pytest.param({'versions': [_sent(body='  ')]}, {'body': '  '}, [], None, id='empty-text'),
    pytest.param({'versions': [_sent(body='same text')]}, {}, [], None, id='case-sensitive'),
    pytest.param({'versions': [_sent(body='Same  text')]}, {}, [], None, id='internal-whitespace'),
    pytest.param({'versions': [_sent()]}, {'body': '\ufeffSame text\ufeff'}, [],
                 ['sent', 'text', True], id='javascript-trim'),
    pytest.param({'assets': [FILM], 'versions': [_sent(body='Different text')]}, {}, [FILM],
                 ['sent', 'video', True], id='shared-video'),
    pytest.param({'assets': [FILM], 'versions': [_sent()]}, {}, [FILM],
                 ['sent', 'video', True], id='video-before-text'),
    pytest.param({'assets': [PICTURE], 'versions': [_sent(body='Different text')]}, {}, [PICTURE],
                 None, id='shared-picture'),
    pytest.param({'assets': [FILM], 'versions': [_sent(body='Different text', account_id='ch-y')]},
                 {}, [FILM], None, id='video-on-other-account'),
    pytest.param({'assets': [FILM], 'versions': [_sent(body='Different text')]}, {},
                 [_asset('video', 'other/feature.mp4')], None, id='different-file-same-name'),
    pytest.param({'versions': [
        _sent(id='undated'), _sent(id='older', receipt={'posted_at': '2026-12-02T16:00:00Z'}),
        _sent(id='newer', receipt={'posted_at': '2026-12-03T16:00:00Z'}),
        _sent(id='uncertain', state='submitted', receipt={'posted_at': '2026-12-04T16:00:00Z'}),
    ]}, {}, [], ['newer', 'text', True], id='latest-confirmed-before-uncertain'),
    pytest.param({'versions': [
        _sent(id='later', state='submitted', receipt={'posted_at': '2026-12-04T16:00:00Z'}),
        _sent(id='earlier', state='unknown_outcome', receipt={'posted_at': '2026-12-03T16:00:00Z'}),
    ]}, {}, [], ['later', 'text', False], id='latest-uncertain'),
])
def test_matcher_agrees_with_screen(monkeypatch, prior, draft, assets, expected):
    from mc import desk_already_posted

    # Use the real projection. The synthetic paths are identities, not files to read.
    monkeypatch.setattr(desk_release_stamp, '_file_sha', lambda *_: 'fixture-sha')
    version = {'id': 'draft', 'account_id': 'ch-x', 'state': 'drafting', **draft}
    piece = {'id': 'current', 'body': 'Same text', 'versions': [version], 'assets': assets}
    store = {'pieces': {'current': piece, 'prior': {'id': 'prior', **prior}}}
    families = desk._v1_pieces(store)
    browser = subprocess.run(
        ['node', '-e', FIND_IN_BROWSER, str(WARNING_JS)], check=True, timeout=10,
        input=json.dumps({'families': families, 'family': families[0]}),
        capture_output=True, text=True,
    )
    hit = desk_already_posted.find(store, piece, version)
    server = [hit.version['id'], hit.what, hit.sure] if hit else None
    assert server == json.loads(browser.stdout) == expected


@pytest.mark.parametrize('one_pass', [False, True], ids=['separate-passes', 'same-pass'])
def test_later_autopilot_version_returns_to_review(world, one_pass):
    configure(world)
    activate()
    first, second = NOW + timedelta(minutes=2), NOW + timedelta(minutes=4)
    date_version(version(world, review=False), first)
    date_version(version(world, piece='p2', vid='v2', review=False), second)
    assert {row['status'] for row in queue().values()} == {'will_send'}

    if not one_pass:
        assert desk_tick.run_once(first)['sent'] == ['v1']
        archived = desk_piece_lifecycle.archive('p1')
        assert archived['archivedAt']
        assert archived['versions'][0]['state'] == 'verified_published'
        assert queue(first)['v2']['code'] == 'already_posted'

    result = desk_tick.run_once(second)
    assert result['errors'] == []
    assert result['sent'] == (['v1'] if one_pass else [])
    assert result['withdrawn'] == ['v2']
    assert world.wire.posts == [('x', 'We shipped restore points.')]
    held = stored('p2', 'v2')
    assert held['state'] == 'needs_review'
    assert held['autopilot_deferred']['code'] == 'already_posted'
    assert queue(second)['v2']['status'] == 'waiting_for_you'


def _prior_send(world, state):
    piece_id, vid = version(world, piece='previous', vid='old', cid=None, project_id='alpha')

    def save(store):
        store['accounts']['ch-x']['label'] = '@clayrune'
        prior = pieces._find_version(store['pieces'][piece_id], vid)
        prior.update(state=state, body='A different saved draft.',
                     receipt={'body': 'We shipped restore points.', 'posted_at': '2026-12-03T16:00:00Z'})

    edit_store(save)


@pytest.mark.parametrize(('state', 'reason'), [
    ('verified_published', 'This text was already posted to @clayrune on Dec 3.'),
    ('unknown_outcome', 'This text may already be on @clayrune. Check the account first.'),
])
def test_activation_preview_and_tick_explain_the_same_refusal(world, state, reason):
    configure(world)
    _prior_send(world, state)
    when = NOW + timedelta(minutes=2)
    date_version(version(world, review=False), when)
    preview = desk_autopilot_preview.preview(CID, limits(include_waiting=True), now=NOW)
    row, = preview['versions']
    assert (row['status'], row['code'], row['reason']) == ('waiting_for_you', 'already_posted', reason)

    activate(include_waiting=True)
    assert desk_tick.run_once(when)['withdrawn'] == ['v1']
    assert stored('p1', 'v1')['autopilot_deferred']['reason'] == reason
    assert world.wire.posts == []


def test_human_approved_repeat_still_sends_at_its_scheduled_time(world):
    configure(world)
    activate()
    _prior_send(world, 'verified_published')
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    reply = world.client.post('/api/desk/pieces/p1/versions/v1/approve', headers=ORIGIN,
                              json={'passcode': 'ok', 'digest': shown(*pair)})
    assert reply.status_code == 200, reply.json
    row = queue()['v1']
    assert (row['state'], row['status'], row['via']) == ('scheduled', 'will_send', 'per_post')
    assert desk_tick.run_once(NOW)['sent'] == []
    assert world.wire.posts == []
    assert desk_tick.run_once(when)['sent'] == ['v1']
    assert world.wire.posts == [('x', 'We shipped restore points.')]


def test_reason_shows_the_local_day_of_the_earlier_post():
    from datetime import datetime

    from mc import desk_already_posted

    # Local times near both ends of one day. Wherever the computer is, one of
    # them falls on another day in UTC (unless the computer itself is on UTC).
    for hour in (0, 23):
        posted_at = datetime(2026, 12, 3, hour, 30).astimezone(timezone.utc).isoformat()
        hit = desk_already_posted.Match({'receipt': {'posted_at': posted_at}}, 'text', True)
        assert desk_already_posted.message(hit, {'label': '@clayrune'}) == (
            'This text was already posted to @clayrune on Dec 3.')
