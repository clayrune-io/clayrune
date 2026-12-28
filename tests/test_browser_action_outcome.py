"""Check the notice boundary independently of Chromium event timing."""
from mc import browser_action_outcome as outcomes


def test_notice_payload_and_viewer_scope():
    pane = {'tabs': {'human': {}, 'lease': {}}}
    observer = outcomes.DocumentOutcomes(pane)
    for target, private in [('human', False), ('lease', True)]:
        observer.watch({'params': {'sessionId': target, 'targetInfo': {
            'type': 'page', 'targetId': target,
        }}}, lease_root=target if private else None, private=private)

    action = outcomes.ActionWindow(pane, 'human', outcomes.checkpoint(pane))
    assert action.fields() == {}

    def response(target, resource_type, host):
        observer.event({'sessionId': target, 'method': 'Network.requestWillBeSent', 'params': {
            'type': resource_type, 'frameId': target, 'requestId': 'first',
            'request': {'url': f'https://user:password@{host}:443/a?query=hidden'},
        }})
        observer.event({'sessionId': target, 'method': 'Network.responseReceived', 'params': {
            'requestId': 'first', 'response': {'status': 503},
        }})

    response('human', 'Fetch', 'tracking.test')
    response('lease', 'Document', 'private.test')
    assert action.fields() == {}
    assert outcomes.notices_after(pane, 0, allow_chat_grant=False) == (1, [])

    response('human', 'Document', 'visible.test')
    notice = {'kind': 'navigation_http_error', 'host': 'visible.test'}
    assert action.fields() == {'notices': [notice]}
    assert outcomes.notices_after(pane, 0, allow_chat_grant=False) == (2, [notice])
    assert outcomes.notices_after(pane, 0)[1] == [
        {'kind': 'navigation_http_error', 'host': 'private.test'}, notice,
    ]
