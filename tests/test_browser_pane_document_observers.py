from itertools import count
from unittest.mock import Mock

from mc.browser_pane_document_observers import DocumentObservers


def test_observers_discard_replies_and_events_from_previous_documents():
    send = Mock(side_effect=count(1))
    callback = Mock()
    observers = DocumentObservers(send)
    observers.register('test', "report('value');", callback)
    observers.attach('tab', 'cdp')

    def navigate(frame):
        return observers.event({'method': 'Page.frameNavigated', 'sessionId': 'cdp',
                                'params': {'frame': frame}})

    def answer(command_id, **result):
        return observers.event({'id': command_id, 'sessionId': 'cdp', 'result': result})

    def binding(token, context):
        return observers.event({
            'method': 'Runtime.bindingCalled', 'sessionId': 'cdp',
            'params': {'name': 'clayruneDocumentEvent', 'payload': f'{token}:test:value',
                       'executionContextId': context}})

    assert not navigate({'id': 'child', 'parentId': 'root'})
    assert send.call_count == 1
    assert not navigate({'id': 'root'})
    send.assert_called_with('Page.createIsolatedWorld',
                            {'frameId': 'root', 'worldName': 'clayrune-browser-observers'},
                            session_id='cdp')
    assert not answer(1, frameTree={'frame': {'id': 'expired'}})
    assert answer(2, executionContextId=7)
    send.assert_called_with('Runtime.addBinding', {'name': 'clayruneDocumentEvent',
                                                   'executionContextId': 7}, session_id='cdp')
    assert answer(3)
    assert answer(4)
    old_token = observers.documents['cdp'].token
    assert binding(old_token, 7)
    callback.assert_called_once_with('tab', 'cdp', 'value')
    callback.reset_mock()

    # A restored context can reuse the same integer ID. Its old token still
    # cannot deliver an event after a new document has become current.
    navigate({'id': 'root'})
    assert answer(5, executionContextId=7)
    assert answer(6)
    assert answer(7)
    new_token = observers.documents['cdp'].token
    assert binding(old_token, 7)
    assert binding(new_token, 9)
    callback.assert_not_called()
    assert binding(new_token, 7)
    callback.assert_called_once_with('tab', 'cdp', 'value')


def test_detaching_tab_drops_inflight_observer_setup():
    send = Mock(return_value=1)
    observers = DocumentObservers(send)
    observers.attach('tab', 'cdp')
    observers.event({'method': 'Target.detachedFromTarget', 'params': {'sessionId': 'cdp'}})
    assert not observers.event({'id': 1, 'result': {'frameTree': {'frame': {'id': 'root'}}}})
    send.assert_called_once_with('Page.getFrameTree', {}, session_id='cdp')
