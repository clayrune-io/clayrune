import json
from unittest.mock import Mock

import pytest

from mc import browser_lease_network, browser_operate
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
            ('Target.setAutoAttach', {'autoAttach': True, 'waitForDebuggerOnStart': True, 'flatten': True}),
            ('Network.enable', {}),
            ('Network.setBypassServiceWorker', {'bypass': True}),
            ('Network.setCacheDisabled', {'cacheDisabled': True}),
            ('Fetch.enable', {'patterns': [{'requestStage': 'Request'},
                                           {'resourceType': 'Document', 'requestStage': 'Response'}]}),
        ]
        children, network, bypass, cache, fetch = commands
        commands.clear()
        guard.event({'id': fetch['id'], 'result': {}})
        guard.event({'id': network['id'], 'result': {}})
        guard.event({'id': cache['id'], 'result': {}})
        guard.event({'id': bypass['id'], 'result': {}})
        assert commands == []
        if index == 0:
            assert not lease.ready.is_set()
        guard.event({'id': children['id'], 'result': {}})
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
    _, _, bypass, _, fetch = commands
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


@pytest.fixture
def document_limits(monkeypatch):
    network = browser_lease_network
    budget = network._Budget()
    monkeypatch.setattr(network, '_budget', budget)
    for key, limit in {'_PROCESS_RESPONSES': 3, '_LEASE_RESPONSES': 2,
                       '_PROCESS_BYTES': 9, '_LEASE_BYTES': 6}.items():
        monkeypatch.setattr(network, key, limit)
    commands = []

    def send(method, params, sid):
        commands.append((method, params, sid))
        return len(commands)

    return network.Documents(send), network.Documents(send), commands, budget


def _buffer_document(documents, request_id, sid, lease):
    documents.start({'requestId': request_id, 'responseStatusCode': 200},
                    ('allowed.test',), sid, lease)


def test_pending_documents_are_limited_across_frames_and_guards(document_limits):
    first, second, commands, budget = document_limits
    _buffer_document(first, 'one', 'frame-a', 'lease-a')
    _buffer_document(first, 'two', 'frame-b', 'lease-a')
    _buffer_document(first, 'over-lease', 'frame-c', 'lease-a')
    assert commands[-1][0] == 'Fetch.failRequest'
    _buffer_document(second, 'three', 'frame-d', 'lease-b')
    _buffer_document(second, 'over-process', 'frame-e', 'lease-c')
    assert commands[-1][0] == 'Fetch.failRequest'
    assert budget.process.count == 3

    first.forget('frame-a')
    _buffer_document(second, 'available-again', 'frame-e', 'lease-c')
    assert commands[-1][0] == 'Fetch.takeResponseBodyAsStream'
    first.clear()
    second.clear()
    assert budget.process.count == 0 and not budget.leases


def test_document_bytes_are_limited_across_frames_and_guards(document_limits):
    first, second, commands, budget = document_limits

    def read_chunk(documents, sid, lease, data):
        _buffer_document(documents, sid, sid, lease)
        assert documents.event({'id': len(commands), 'result': {'stream': sid}}, lambda _: True)
        assert documents.event({'id': len(commands), 'result': {'data': data}}, lambda _: True)

    read_chunk(first, 'frame-a', 'lease-a', '12345')
    read_chunk(first, 'frame-b', 'lease-a', '12')
    assert commands[-1][0] == 'Fetch.failRequest'
    read_chunk(second, 'frame-c', 'lease-b', '1234')
    assert budget.process.size == 9 and budget.process.count == 2
    read_chunk(second, 'frame-d', 'lease-c', '1')
    assert commands[-1][0] == 'Fetch.failRequest'
    assert budget.process.size == 9 and budget.process.count == 2

    first.forget('frame-a')
    assert second.event({'id': next(iter(second.pending)), 'result': {'eof': True}}, lambda _: True)
    assert commands[-1][0] == 'Fetch.fulfillRequest'
    assert budget.process.size == 0 and budget.process.count == 0 and not budget.leases
