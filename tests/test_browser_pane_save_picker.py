from unittest.mock import patch

import pytest

from mc import browser_pane_save_picker as save_picker


def human_pane():
    return {'active_target_id': 'page', 'tabs': {'page': {'url': 'https://example.org/'}}}


def test_html_upload_keeps_its_existing_picker():
    pane = human_pane()
    assert not save_picker.take_node_less_chooser(pane, 'page', {'backendNodeId': 123})
    assert 'save_picker_notice' not in pane


@pytest.mark.parametrize('active,tab,disposition,grants', [
    ('page', {'agent_control': True}, 'agent-control', set()),
    ('page', {}, 'agent-popup', set()),
    ('page', {}, 'hidden', set()),
    ('other', {}, 'focus', set()),
    ('page', {}, 'focus', {'page'}),
])
def test_native_file_picker_notice_is_human_only(active, tab, disposition, grants):
    pane = human_pane()
    pane.update(active_target_id=active, page_disposition={'page': disposition}, chat_grant_targets=grants)
    pane['tabs']['page'].update(tab)
    assert save_picker.take_node_less_chooser(pane, 'page', {'mode': 'selectSingle'})
    assert 'save_picker_notice' not in pane


def test_native_file_picker_notice_is_rate_limited():
    pane = human_pane()
    with patch.object(save_picker, 'monotonic', side_effect=[10, 11, 16]):
        assert save_picker.take_node_less_chooser(pane, 'page', {})
        assert pane['save_picker_notice'] == {'target_id': 'page', 'id': 1}
        assert save_picker.take_node_less_chooser(pane, 'page', {})
        assert pane['save_picker_notice_seq'] == 1
        assert save_picker.take_node_less_chooser(pane, 'page', {})
        assert pane['save_picker_notice_seq'] == 2
