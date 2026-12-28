from queue import Queue

from flask import Flask
import pytest

from mc import browser_pane_date_picker as date_picker, caller_attribution, state
from mc.blueprints import browser_routes


@pytest.mark.parametrize(('kind', 'attributes', 'value', 'expected'), [
    ('date', {'min': '2028-02-28', 'max': '2028-03-05', 'step': '2'}, '2028-03-01', True),
    ('date', {'min': '2028-02-28', 'max': '2028-03-05', 'step': '2'}, '2028-02-29', False),
    ('date', {}, '2027-02-29', False),
    ('date', {}, '10000-02-29', True),
    ('month', {'base': '2027-02', 'step': '2'}, '2027-05', False),
    ('month', {'base': '2027-02', 'step': '2'}, '2027-06', True),
    ('month', {}, '2027-13', False),
    ('week', {}, '2027-W53', False),
    ('week', {'step': '2', 'min': '2020-W53'}, '2021-W02', True),
    ('time', {'min': '21:30', 'max': '06:30', 'step': '1800'}, '00:30', True),
    ('time', {'min': '21:30', 'max': '06:30', 'step': '1800'}, '12:30', False),
    ('time', {'step': 'any'}, '24:01', False),
    ('datetime-local', {'min': '2027-02-10T09:30:24.015', 'step': '0.005'}, '2027-02-10T09:30:24.020', True),
    ('datetime-local', {'min': '2027-02-10T09:30:24.015', 'step': '0.005'}, '2027-02-10T09:30:24.019', False),
    ('date', {}, '', True),
    ('date', {'required': True}, '', False),
])
def test_picker_constraints(kind, attributes, value, expected):
    menu = dict(type=kind, min='', max='', step='', base='', required=False)
    menu.update(attributes)
    assert date_picker.allowed(menu, value) is expected


@pytest.mark.parametrize(('status', 'active', 'tab', 'disposition', 'chat_grant', 'code', 'error'), [
    (caller_attribution.UNATTRIBUTED, 'page', {}, 'human', False, 202, None),
    (caller_attribution.ATTRIBUTED, 'page', {}, 'human', False, 403, 'human_only'),
    (caller_attribution.UNAVAILABLE, 'page', {}, 'human', True, 403, 'caller_unknown'),
    (caller_attribution.UNATTRIBUTED, 'other', {}, 'human', False, 409, 'date_picker_changed'),
    (caller_attribution.UNATTRIBUTED, 'page', {'agent_control': True}, 'human', False, 409, 'date_picker_changed'),
    (caller_attribution.UNATTRIBUTED, 'page', {}, 'agent-popup', False, 409, 'date_picker_changed'),
    (caller_attribution.UNATTRIBUTED, 'page', {}, 'hidden', False, 409, 'date_picker_changed'),
])
def test_answer_uses_dashboard_and_active_human_tab(monkeypatch, status, active, tab, disposition,
                                                     chat_grant, code, error):
    monkeypatch.setattr(caller_attribution, 'request_attribution',
                        lambda *a, **k: caller_attribution.Attribution(status, None, None, 'test'))
    menu = {'id': 'menu', 'target_id': 'page', 'type': 'date', 'value': '', 'min': '', 'max': '',
            'step': '', 'base': '', 'required': False}
    queued = Queue()
    session = {'status': 'running', 'tabs': {'page': tab}, 'active_target_id': active,
               'page_disposition': {'page': disposition}, 'date_picker': menu, 'cmd_queue': queued,
               'chat_grant_targets': {'page'} if chat_grant else set()}
    monkeypatch.setitem(state.browser_sessions, 'picker-test', session)
    app = Flask(__name__)
    app.register_blueprint(browser_routes.bp)
    client = app.test_client()
    answer = {
        'session_id': 'picker-test', 'target_id': 'page', 'id': 'menu',
        'action': 'apply', 'value': '2027-02-13',
    }
    response = client.post('/api/browser/date-picker', json=answer)
    assert response.status_code == code
    assert response.json.get('error') == error
    if code == 202:
        replay = client.post('/api/browser/date-picker', json=answer)
        assert replay.status_code == 409
        assert queued.get_nowait() == ('_date_picker_answer', {'menu': menu, 'value': '2027-02-13'})
        assert queued.empty()
    else:
        assert queued.empty()
