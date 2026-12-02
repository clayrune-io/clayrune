import json
from unittest.mock import Mock

import pytest

from mc import browser_operate
from mc.browser_control_lease import DocumentGuard, Lease


def _attachment(target_id, *, url='', kind='page', parent_sid=None, **info):
    event = {
        'method': 'Target.attachedToTarget',
        'params': {
            'sessionId': 'sid-' + target_id,
            'waitingForDebugger': True,
            'targetInfo': {'type': kind, 'url': url, 'targetId': target_id, **info},
        },
    }
    if parent_sid:
        event['sessionId'] = parent_sid
    return event


@pytest.fixture
def guarded_tab():
    profile = 'test-profile'
    browser_operate.set_enabled(True)
    browser_operate.set_domains(profile, ['allowed.test'])
    lease = Lease('about:blank#lease', profile, ('allowed.test',), browser_operate.grant(profile))
    commands = []
    guard = DocumentGuard({'control_lease_markers': {lease.marker: lease}}, Mock(
        send=lambda payload: commands.append(json.loads(payload)),
    ))
    return guard, lease, commands


def test_bypass_is_sent_on_every_lease_target_before_resume(guarded_tab):
    guard, lease, commands = guarded_tab
    assert guard.match(_attachment('dashboard', url='https://allowed.test')) is None
    assert commands == []

    for index, target in enumerate((
        _attachment('root', url=lease.marker),
        _attachment('popup', openerId='root'),
        _attachment('frame', kind='iframe', parent_sid='sid-popup'),
    )):
        match = guard.match(target)
        assert match == (lease, index == 0)
        guard.attached(target, *match)
        sid = target['params']['sessionId']
        assert all(command['sessionId'] == sid for command in commands)
        assert [(command['method'], command['params']) for command in commands] == [
            ('Network.enable', {}),
            ('Network.setBypassServiceWorker', {'bypass': True}),
            ('Network.setCacheDisabled', {'cacheDisabled': True}),
            ('Fetch.enable', {'patterns': [{'requestStage': 'Request'},
                                           {'resourceType': 'Document', 'requestStage': 'Response'}]}),
        ]
        network, bypass, cache, fetch = commands
        commands.clear()
        guard.event({'id': fetch['id'], 'result': {}})
        guard.event({'id': network['id'], 'result': {}})
        guard.event({'id': cache['id'], 'result': {}})
        assert commands == []
        if index == 0:
            assert not lease.ready.is_set()
        guard.event({'id': bypass['id'], 'result': {}})
        resume, = commands
        commands.clear()
        assert (resume['sessionId'], resume['method'], resume['params']) == (
            sid, 'Runtime.runIfWaitingForDebugger', {},
        )
        guard.event({'id': resume['id'], 'result': {}})
        assert lease.ready.is_set()
        assert commands == []


def test_bypass_error_closes_the_tab_without_releasing_it(guarded_tab):
    guard, lease, commands = guarded_tab
    event = _attachment('root', url=lease.marker)
    guard.attached(event, lease, True)
    _, bypass, _, fetch = commands
    commands.clear()
    guard.event({'id': bypass['id'], 'error': {'message': 'setup failed'}})
    guard.event({'id': fetch['id'], 'result': {}})

    assert lease.stopped and lease.ready.is_set()
    assert [(cmd['method'], cmd['params']) for cmd in commands] == [
        ('Target.closeTarget', {'targetId': 'root'}),
    ]


def test_an_unpaused_child_revokes_the_root(guarded_tab):
    guard, lease, commands = guarded_tab
    root = _attachment('root', url=lease.marker)
    guard.attached(root, lease, True)
    commands.clear()
    child = _attachment('frame', kind='iframe', parent_sid='sid-root')
    child['params']['waitingForDebugger'] = False
    assert guard.match(child) == (lease, False)
    guard.attached(child, lease, False)
    assert lease.stopped and lease.ready.is_set()
    assert [command['method'] for command in commands] == ['Target.closeTarget']
