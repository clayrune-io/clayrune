from unittest.mock import Mock

import pytest

from mc.browser_pane_fullscreen import Fullscreen


def native_event(state):
    return {'method': 'Runtime.bindingCalled',
            'params': {'name': 'clayruneFullscreenChanged', 'payload': state}}


@pytest.mark.parametrize('tab_fields,disposition,active,grants', [
    ({'agent_control': True}, 'agent-control', 'page', set()),
    ({}, 'agent-popup', 'page', set()),
    ({}, 'hidden', 'page', set()),
    ({}, 'focus', 'other', set()),
    ({}, 'focus', 'page', {'page'}),
])
def test_agent_and_background_tabs_do_not_publish_fullscreen(tab_fields, disposition, active, grants):
    pane = {'active_target_id': active, 'device_mode': 'desktop', 'view': (1120, 685),
            'tabs': {'page': {'url': 'https://example.org/', **tab_fields}},
            'page_disposition': {'page': disposition}, 'chat_grant_targets': grants}
    send = Mock()
    fullscreen = Fullscreen(pane, send, lambda *_: 'page')
    assert fullscreen.event(native_event('on'))
    assert 'fullscreen' not in pane
    send.assert_not_called()


def test_phone_fullscreen_leaves_mobile_device_metrics_alone():
    pane = {'active_target_id': 'page', 'device_mode': 'mobile', 'view': (390, 732),
            'tabs': {'page': {'url': 'https://example.org/'}}}
    send = Mock()
    fullscreen = Fullscreen(pane, send, lambda *_: 'page')
    assert fullscreen.event(native_event('on'))
    assert pane['fullscreen'] == {'target_id': 'page'}
    assert fullscreen.event(native_event('off'))
    assert pane['fullscreen'] is None
    send.assert_not_called()
