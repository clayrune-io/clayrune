"""One chat moves between vendors on a person's click (mc/chat_engine_switch.py)."""
import json
from unittest.mock import Mock

import pytest

from mc import agent_runtime as art, allowance_state, caller_attribution as ca, state
from mc import chat_engine_switch as ces, engine_fallback
from mc.blueprints import agent_routes as ar
from mc.core import TimestampedLines

PROJECT = 'engine-switch-test'
SID = 'chat00000001'
CLAUDE_ID = '11111111-aaaa-4bbb-8ccc-000000000001'
CODEX_ID = '22222222-aaaa-4bbb-8ccc-000000000002'
ORIGIN = {'Origin': 'http://localhost:5199'}
SEND = f'/api/project/{PROJECT}/agent/send'
ENGINE = f'/api/project/{PROJECT}/agent/{SID}/engine'
LINE = '[Now on Codex. The conversation so far was carried over.]'


def _health(installed=True, status='ok'):
    return art.HealthStatus(installed=installed, binary_path=None, version='1',
                            auth_state=art.AuthState(status=status))


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.mp = tmp_path, monkeypatch
        self.project = {'id': PROJECT, 'project_path': str(tmp_path / 'proj'), 'name': 'Fixture',
                        'provider': 'claude', 'use_streaming_agent': False}
        (tmp_path / 'proj').mkdir()
        self.health = {name: _health(installed=name in ('claude', 'codex', 'gemini')) for name in art._RUNTIMES}
        self.started = []          # (vendor, task text)
        self.fail = None
        for runtime in art.available_runtimes():
            monkeypatch.setattr(runtime, 'health_check', lambda n=runtime.name: self.health[n], raising=False)
            monkeypatch.setattr(runtime, 'probe_allowance', lambda: None, raising=False)
            monkeypatch.setattr(runtime, 'dispatch', self._dispatch(runtime.name), raising=False)
            if runtime.name != 'gemini':
                monkeypatch.setattr(runtime, 'transcript_path', self._path, raising=False)

    def _path(self, _project, native):
        path = self.tmp / f'{native}.jsonl'
        return path if path.is_file() else None

    def _dispatch(self, name):
        def dispatch(**kw):
            if self.fail:
                raise self.fail
            self.started.append((name, kw['task'], kw))
            return art.SessionHandle(
                mc_session_id=kw['mc_session_id'], provider=name, mode='A',
                project_path=kw['project_path'], project_id=kw['project_id'],
                session_dict=kw['session_dict'], started_at='2026-12-23T00:00:00Z',
                capabilities=None, meta={})
        return dispatch

    def claude_transcript(self, turns, native=CLAUDE_ID):
        rows = [{'type': role, 'uuid': str(i), 'timestamp': f'2026-12-23T10:00:{i:02d}.000Z',
                 'message': {'role': role, 'content': [{'type': 'text', 'text': text}]}}
                for i, (role, text) in enumerate(turns)]
        (self.tmp / f'{native}.jsonl').write_text('\n'.join(map(json.dumps, rows)), 'utf-8')

    def codex_transcript(self, turns, native=CODEX_ID):
        """As Codex 0.17x writes it: its own rules record first, then Clayrune's
        context and the first message as one CRLF record."""
        rows = [('user', '# AGENTS.md instructions for C:\\x\n\n<INSTRUCTIONS>\nBe brief.\n</INSTRUCTIONS>')]
        for i, (role, text) in enumerate(turns):
            if not i:
                text = f'--- SYSTEM ---\nYou are managed by Clayrune.\n\n---\n\n{text}'
            rows.append((role, text.replace('\n', '\r\n') if role == 'user' else text))
        (self.tmp / f'{native}.jsonl').write_text('\n'.join(json.dumps({
            'type': 'response_item', 'timestamp': f'2026-12-23T11:00:{i:02d}.000Z',
            'payload': {'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}]}})
            for i, (role, text) in enumerate(rows)), 'utf-8')

    def chat(self, *, live=True, **fields):
        row = {'session_id': SID, 'project_id': PROJECT, 'provider': 'claude',
               'claude_session_id': CLAUDE_ID, 'provider_session_id': '', 'trigger_type': 'manual',
               'trigger_id': '', 'task': 'Remember the word', 'status': 'idle',
               'started_at': '2026-12-23T10:00:00+00:00', 'ts': '2026-12-23T10:00:00+00:00', **fields}
        ar._save_agent_log(PROJECT, [row])
        if live:
            state.agent_sessions[SID] = dict(
                row, proc=None, mode='B', process_alive=False,
                log_lines=TimestampedLines(['\n> Ron: Remember the word mango\n', 'Noted.']))
        return row

    def row(self):
        return ar._load_agent_log(PROJECT)[0]

    def send(self, message='What was the word?', **body):
        return self.client.post(SEND, headers=ORIGIN, json={'session_id': SID, 'message': message, **body})


@pytest.fixture
def rig(tmp_path, monkeypatch):
    import server

    rig = Rig(tmp_path, monkeypatch)
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, 'load_project', lambda pid, *a, **k: rig.project if pid == PROJECT else None)
    monkeypatch.setattr(ca, 'request_attribution', lambda *a: ca.Attribution(ca.UNATTRIBUTED))
    monkeypatch.setattr(ces, '_health', {})
    monkeypatch.setattr(ces, '_answered', ces.OrderedDict())
    monkeypatch.setattr(allowance_state, '_STATE', {})
    monkeypatch.setattr(allowance_state, '_save', lambda: None)
    monkeypatch.setitem(state.CONFIG, engine_fallback.CONFIG_KEY, [])
    monkeypatch.setitem(state.CONFIG, 'user_name', 'Ron')
    monkeypatch.setitem(state.CONFIG, 'worktree_isolation', False)
    monkeypatch.setattr(ar.get_manager(PROJECT), 'ensure_guardian', Mock())
    monkeypatch.setattr(ar, '_build_agent_context', Mock(return_value='CTX'))
    monkeypatch.setattr(ar, '_build_claude_flags', Mock(return_value=[]))
    monkeypatch.setattr(ar, '_resolve_claude', Mock(return_value='claude-test'))
    monkeypatch.setattr(ar, '_sysprompt_file_args', Mock(return_value=([], None)))
    for name in ('_read_agent_stream', '_hide_windows_delayed', '_register_process',
                 '_unregister_process', '_write_usage_breakdown_turn_start_checkpoint',
                 '_log_agent_activity'):
        monkeypatch.setattr(ar, name, Mock())

    def spawn(argv, *a, **k):
        if rig.fail:
            raise rig.fail
        rig.started.append(('claude', argv[argv.index('-p') + 1], argv))
        return Mock(pid=4321, **{'poll.return_value': None})
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)
    snapshot = dict(state.agent_sessions)
    state.agent_sessions.clear()
    rig.client = server.app.test_client()
    rig.claude_transcript([('user', 'Remember the word mango'), ('assistant', 'Noted.')])
    yield rig
    state.agent_sessions.clear()
    state.agent_sessions.update(snapshot)


def _pick(rig, provider='codex', model=''):
    return rig.client.post(ENGINE, headers=ORIGIN, json={'provider': provider, 'model': model})


def _exhaust(vendor):
    allowance_state.record_exhaustion(vendor, limit_kind='usage_limit', resets_at_display='tomorrow 9:00')


# ── 1. the switch ───────────────────────────────────────────────────────────

def test_pick_applies_on_the_next_message_under_the_same_chat_id(rig):
    rig.chat()
    assert _pick(rig).json['pending'] is True
    assert rig.started == [] and state.agent_sessions[SID]['provider'] == 'claude'
    response = rig.send()
    assert response.status_code == 200, response.json
    assert response.json['engine_switched'] == {'from': 'claude', 'to': 'codex', 'line': LINE}
    (vendor, text, kw), = rig.started
    assert vendor == 'codex' and kw['mc_session_id'] == SID and not kw['resume_id']
    assert 'User: Remember the word mango' in text and text.endswith('What was the word?')
    live = state.agent_sessions[SID]
    assert live['provider'] == 'codex' and not live.get('claude_session_id')
    assert not live.get(ces.CHOICE) and ces.stub_of(live) is None
    assert not live.get('_native_context_pending')
    assert kw['project_path'] == rig.project['project_path']


def test_open_stream_shows_new_engine_after_nonzero_epoch(rig):
    epoch = 1_700_000_000
    rig.chat(log_epoch=epoch)
    old = state.agent_sessions[SID]
    old.update(status='running', mode='A')
    path = f'/api/project/{PROJECT}/agent'
    with rig.client.get(f'{path}/stream?session={SID}&since=2&log_epoch={epoch}', buffered=False) as stream:
        def event():
            return json.loads(next(stream.response).decode().removeprefix('data: '))

        assert event()['type'] == 'turn_start'
        assert _pick(rig).status_code == 200
        assert rig.send().status_code == 200
        reset = event()
        assert reset['type'] == 'reset'
        assert reset['log_epoch'] > epoch
        assert LINE in reset['log_lines']
        state.agent_sessions[SID]['log_lines'].append('The new engine is answering.')
        output = event()
        assert output['text'] == 'The new engine is answering.'
        assert output['log_epoch'] == reset['log_epoch']
        status = rig.client.get(f'{path}/status').json['sessions'][0]
        assert status['log_epoch'] == reset['log_epoch']


def test_old_vendor_ids_model_and_effort_do_not_travel(rig):
    rig.chat(pinned_model='claude-opus-5', agent_model='claude-opus-5', requested_effort='max')
    _pick(rig)
    assert rig.send().status_code == 200
    _, _, kw = rig.started[0]
    assert not (kw['model'] or '').startswith('claude') and kw['effort'] != 'max'
    row = rig.row()
    assert row['provider'] == 'codex' and not row.get('claude_session_id')
    assert not (row.get('pinned_model') or '').startswith('claude')
    assert row[ces.LINEAGE][0]['native_id'] == CLAUDE_ID and row['task'] == 'Remember the word'


def test_there_and_back_again(rig):
    rig.chat()
    _pick(rig)
    assert rig.send().status_code == 200
    live = state.agent_sessions[SID]
    rig.codex_transcript([('user', rig.started[0][1]), ('assistant', 'The word was mango.')])
    live.update(status='idle', provider_session_id=CODEX_ID, proc=None)
    live['log_lines'].append('The word was mango.')
    assert _pick(rig, 'claude').status_code == 200
    response = rig.send('And once more?')
    assert response.status_code == 200, response.json
    vendor, text, argv = rig.started[1]
    assert vendor == 'claude' and '-r' not in argv
    assert text.count('User: Remember the word mango') == 1 and 'The word was mango.' in text
    assert text.count('What was the word?') == 1
    assert 'AGENTS.md' not in text and 'managed by Clayrune' not in text
    row = rig.row()
    assert [s['provider'] for s in row[ces.LINEAGE]] == ['claude', 'codex']
    assert row['provider'] == 'claude' and row.get('claude_session_id', '') != CLAUDE_ID
    shown = ''.join(state.agent_sessions[SID]['log_lines'])
    assert shown.index('Remember the word mango') < shown.index('Now on Codex') < shown.index('Now on Claude')


def test_pick_survives_a_restart(rig):
    rig.chat()
    _pick(rig, model='')
    state.agent_sessions.clear()                      # the restart
    assert rig.row()[ces.CHOICE] == {'provider': 'codex', 'model': ''}
    response = rig.send()
    assert response.status_code == 200, response.json
    assert rig.started[0][0] == 'codex' and 'mango' in rig.started[0][1]
    assert ces.CHOICE not in rig.row()
    shown = ''.join(state.agent_sessions[SID]['log_lines'])
    assert 'Remember the word mango' in shown and 'read-only history' not in shown


def test_restart_between_the_vendors_still_continues_on_the_new_one(rig):
    """Moved, then killed before the new vendor wrote its id."""
    rig.chat(live=False, provider='codex', claude_session_id='',
             engine_lineage=[{'provider': 'claude', 'native_id': CLAUDE_ID, 'line': LINE, 'at': None}])
    response = rig.send()
    assert response.status_code == 200, response.json
    assert rig.started[0][0] == 'codex' and 'mango' in rig.started[0][1]


def test_running_turn_is_stopped_and_its_queue_carried(rig, monkeypatch):
    rig.chat(status='running')
    proc = Mock(pid=99, **{'poll.return_value': None})
    live = state.agent_sessions[SID]
    live.update(status='running', proc=proc, process_alive=True, pending_followups=['Also the colour?'])
    kill = Mock(side_effect=lambda p: setattr(p.poll, 'return_value', 0))
    monkeypatch.setattr(ar, '_kill_agent_proc', kill)
    assert _pick(rig).status_code == 200
    kill.assert_not_called()                          # the pick leaves the turn alone
    response = rig.send()
    assert response.status_code == 200, response.json
    kill.assert_called_once_with(proc)
    text = rig.started[0][1]
    assert text.index('Also the colour?') < text.index('What was the word?')


def test_double_click_runs_the_message_once(rig):
    rig.chat()
    switch = {'provider': 'codex', 'model': '', 'request_id': 'click-1'}
    first = rig.send(switch_engine=switch)
    second = rig.send(switch_engine=switch)
    assert first.status_code == second.status_code == 200
    assert second.json['duplicate'] is True and len(rig.started) == 1


def test_a_second_tab_during_the_move_is_refused(rig):
    rig.chat()
    live = state.agent_sessions[SID]
    state.agent_sessions[SID] = {**live, ces._STUB_LINES: TimestampedLines(), 'provider': 'codex',
                                 '_native_context_pending': True}
    response = rig.send(switch_engine={'provider': 'codex', 'request_id': 'other'})
    assert response.status_code == 409 and response.json['delivered'] is False
    assert rig.started == []


@pytest.mark.parametrize('break_it, words', [
    (lambda r: r.health.update(codex=_health(installed=False)), 'Codex is not installed on this computer.'),
    (lambda r: r.health.update(codex=_health(status='not_logged_in')), 'Codex is not signed in on this computer.'),
    (lambda r: _exhaust('codex'), 'Codex is out of allowance'),
])
def test_vendor_that_cannot_run_keeps_the_old_engine_and_the_message(rig, break_it, words):
    rig.chat()
    _pick(rig)
    break_it(rig)
    ces._health.clear()
    refused = rig.send()
    assert refused.status_code == 409 and words in refused.json['error']
    assert refused.json['delivered'] is False and rig.started == []
    live = state.agent_sessions[SID]
    assert live['provider'] == 'claude' and live['claude_session_id'] == CLAUDE_ID
    assert rig.row()['claude_session_id'] == CLAUDE_ID and ces.CHOICE not in rig.row()
    assert _pick(rig).status_code == 409             # and it cannot be picked now


@pytest.mark.parametrize('live', [True, False])
def test_failed_start_puts_the_chat_back(rig, live):
    rig.chat(live=live)
    before = rig.row()
    rig.fail = OSError('codex would not start')
    response = rig.send(switch_engine={'provider': 'codex'})
    assert response.status_code == 409, response.json
    assert 'Codex did not start' in response.json['error']
    row = rig.row()
    assert (row['provider'], row['claude_session_id']) == ('claude', CLAUDE_ID)
    assert row['task'] == before['task'] and ces.LINEAGE not in row
    if live:
        assert state.agent_sessions[SID]['claude_session_id'] == CLAUDE_ID
        assert ces.stub_of(state.agent_sessions[SID]) is None
    else:
        assert SID not in state.agent_sessions


def test_unreadable_history_refuses_before_stopping_anything(rig, monkeypatch):
    rig.chat()
    (rig.tmp / f'{CLAUDE_ID}.jsonl').unlink()
    stop = Mock()
    monkeypatch.setattr(ar, '_stop_session', stop)
    response = rig.send(switch_engine={'provider': 'codex'})
    assert response.status_code == 409 and 'nothing to carry over' in response.json['error']
    stop.assert_not_called()


def test_a_chat_that_talks_about_handoffs_is_not_mistaken_for_a_failed_one(rig):
    rig.claude_transcript([('user', 'Real handoff unavailable: why? [7 earlier turn(s) omitted for length]'),
                           ('assistant', 'Noted.')])
    rig.chat()
    response = rig.send(switch_engine={'provider': 'codex'})
    assert response.json['engine_switched']['line'] == LINE


def test_agents_and_unattended_chats_cannot_switch(rig, monkeypatch):
    rig.chat(trigger_type='schedule', trigger_id='nightly')
    assert 'unattended run' in _pick(rig).json['error']
    assert rig.client.get(ENGINE).json['fixed']
    monkeypatch.setattr(ca, 'request_attribution', lambda *a: ca.Attribution(ca.ATTRIBUTED, 'other'))
    assert _pick(rig).status_code == 403
    assert rig.send(switch_engine={'provider': 'codex'}).status_code == 403
    assert rig.started == []


def test_incognito_switch_writes_no_row(rig):
    rig.chat(incognito=True)
    ar._save_agent_log(PROJECT, [])
    _pick(rig)
    assert ar._load_agent_log(PROJECT) == []
    response = rig.send()
    assert response.status_code == 200, response.json
    assert rig.started[0][0] == 'codex' and rig.started[0][2]['incognito'] is True
    assert ar._load_agent_log(PROJECT) == []
    ar._log_agent_activity.assert_not_called()


def test_live_gemini_chat_hands_over_every_turn(rig):
    rig.chat(provider='gemini', claude_session_id='', provider_session_id='gem-1')
    live = state.agent_sessions[SID]
    live['log_lines'] = TimestampedLines([
        '\n> Ron: First question\n', 'First answer.', '\n> Ron: Second question\n', 'Second answer.'])
    response = rig.send(switch_engine={'provider': 'codex'})
    assert response.status_code == 200, response.json
    text = rig.started[0][1]
    for said in ('First question', 'First answer.', 'Second question', 'Second answer.'):
        assert text.count(said) == 1
    assert response.json['engine_switched']['line'] == LINE
    # Gemini keeps no transcript: scrolling up after a restart reads its turns
    # back from the handoff that opens the Codex one.
    rig.codex_transcript([('user', text), ('assistant', 'Hello from Codex.')])
    row = dict(rig.row(), provider_session_id=CODEX_ID)
    ar._save_agent_log(PROJECT, [row])
    state.agent_sessions.clear()
    lines = rig.client.get(f'/api/project/{PROJECT}/session/{SID}/reconstruct').json['log_lines']
    shown = ''.join(lines)
    assert shown.index('First question') < shown.index('Second answer.') < shown.index('Now on Codex')
    assert shown.index('Now on Codex') < shown.index('Hello from Codex.')


def test_cold_gemini_chat_says_what_was_lost(rig):
    rig.chat(live=False, provider='gemini', claude_session_id='', provider_session_id='gem-1', summary='Done.')
    line = rig.send(switch_engine={'provider': 'codex'}).json['engine_switched']['line']
    assert line == ('[Now on Codex. Gemini keeps no saved history, so only the first message and '
                    'the last answer were carried over.]')


# ── 2. what the chat shows ──────────────────────────────────────────────────

def test_left_out_turns_are_counted(rig, monkeypatch):
    monkeypatch.setattr(ar, '_HANDOFF_MAX_CHARS', 200)
    rig.claude_transcript([(role, f'{role} {i} ' + 'x' * 60) for i in range(5) for role in ('user', 'assistant')])
    rig.chat()
    line = rig.send(switch_engine={'provider': 'codex'}).json['engine_switched']['line']
    assert line == ('[Now on Codex. The conversation so far was carried over. '
                    'The oldest 8 messages were left out because the chat is long.]')


def test_one_rail_row_and_earlier_turns_after_a_restart(rig):
    rig.chat()
    assert rig.send(switch_engine={'provider': 'codex'}).status_code == 200
    rig.codex_transcript([('user', rig.started[0][1]), ('assistant', 'Mango.')])
    ar._save_agent_log(PROJECT, [dict(rig.row(), provider_session_id=CODEX_ID, status='completed')])
    state.agent_sessions.clear()
    body = rig.client.get(f'/api/project/{PROJECT}/session/{SID}/reconstruct').json
    shown = ''.join(body['log_lines'])
    assert body['provider'] == 'codex'
    assert shown.count('Remember the word mango') == 1 and shown.count('What was the word?') == 1
    assert shown.index('Noted.') < shown.index('Now on Codex') < shown.index('Mango.')

    record = rig.row()
    rows = [{'mc_session_id': SID, 'provider_session_id': CODEX_ID, 'mtime': 3},
            {'session_id': 'unrelated', 'mtime': 2},
            {'session_id': CLAUDE_ID, 'claude_session_id': CLAUDE_ID, 'mtime': 1, 'rolled_from': ['older']}]
    folded = ces.fold_rows(rows, [record])
    assert [r.get('mc_session_id') or r['session_id'] for r in folded] == [SID, 'unrelated']
    assert folded[0]['rolled_from'] == ['older']


# ── 3. the menu ─────────────────────────────────────────────────────────────

def test_menu_lists_signed_in_vendors_with_the_chats_own_first(rig):
    rig.health['gemini'] = _health(status='not_logged_in')
    rig.chat(provider='codex', claude_session_id='', provider_session_id=CODEX_ID)
    _exhaust('claude')
    body = rig.client.get(ENGINE).json
    assert [(g['provider'], g['current']) for g in body['groups']] == [('codex', True), ('claude', False)]
    assert body['groups'][0]['models'] and not body['groups'][0]['blocked']
    assert 'out of allowance' in body['groups'][1]['blocked']


def test_same_vendor_pick_pins_the_model_on_a_codex_chat(rig):
    rig.chat(provider='codex', claude_session_id='', provider_session_id=CODEX_ID,
             engine_choice={'provider': 'claude', 'model': ''})
    model = art.get_runtime('codex').model_choices()[0][0]
    assert _pick(rig, 'codex', model).status_code == 200
    assert rig.row()['pinned_model'] == model and ces.CHOICE not in rig.row()
    assert _pick(rig, 'codex', 'claude-opus-5-5').status_code == 400


# ── 4. the limit card ───────────────────────────────────────────────────────

def _refused(body, status=409):
    from flask import jsonify
    return jsonify(body), status


def test_refused_send_offers_the_first_vendor_that_can_run(rig, monkeypatch):
    import server
    rig.chat()
    _exhaust('claude')
    with server.app.test_request_context(SEND, method='POST', headers=ORIGIN, json={
            'session_id': SID, 'message': 'hi'}):
        from flask import request
        request.view_args = {'project_id': PROJECT}
        body = ces.with_offer(_refused({'error': 'x', 'allowance_exhausted': True, 'vendor': 'claude'}))[0].json
        assert body['engine_offer']['provider'] == 'codex' and body['error'] == 'x'
        assert body['engine_offer']['prompt'] == (
            f"Claude is out of allowance ({allowance_state.resets_clause(allowance_state.get('claude'))}). "
            'Continue on Codex?')
        monkeypatch.setitem(state.CONFIG, engine_fallback.CONFIG_KEY, [{'provider': 'gemini', 'model': ''}])
        body = ces.with_offer(_refused({'allowance_blocked': True, 'blocked_provider': 'claude'}))[0].json
        assert body['engine_offer']['provider'] == 'gemini'
        kept = _refused({'allowance_blocked': True, 'blocked_provider': 'claude', 'tier_fallback': {'model': 'x'}})
        assert ces.with_offer(kept) is kept


def test_real_refusal_then_continue_sends_the_message_once(rig):
    rig.chat(live=False)
    _exhaust('claude')
    refused = rig.send()
    assert refused.status_code >= 400 and rig.started == []
    offer = refused.json['engine_offer']
    done = rig.send(switch_engine={'provider': offer['provider'], 'model': offer['model'], 'request_id': 'r1'})
    assert done.status_code == 200, done.json
    assert [v for v, *_ in rig.started] == ['codex']


def test_unattended_refusal_gets_no_offer(rig):
    rig.chat(trigger_type='schedule', trigger_id='nightly')
    _exhaust('claude')
    refused = rig.send()
    assert refused.status_code >= 400 and 'engine_offer' not in refused.json


def test_cold_chat_still_revives_when_no_other_vendor_can_take_it(rig):
    rig.chat(live=False)
    for vendor in ('claude', 'codex', 'gemini'):
        _exhaust(vendor)
    assert rig.send().status_code == 200
    assert [v for v, *_ in rig.started] == ['claude']


# ── the opening turn of a Codex rollout ─────────────────────────────────────

def test_codex_opening_is_read_raw_and_shown_as_typed(rig):
    from mc import handoff_opening
    body = ('=== Prior conversation, started on claude (session abc-1), handed off here ===\n\n'
            'User: Remember mango\n\nAssistant: Noted.\n\n' + art.HANDOFF_FOOTER)
    rig.codex_transcript([('user', f'[Now 2026-12-23 11:00 PST]\n\n{body}\n\nWhat was it?'), ('assistant', 'Mango.')])
    path = rig.tmp / f'{CODEX_ID}.jsonl'
    opening = handoff_opening.raw_opening('codex', path)
    assert opening.startswith('=== Prior conversation') and '\r' not in opening
    turns = art.get_runtime('codex').extract_chat_turns_with_ts(path)
    assert [(r, t) for r, t, _ in handoff_opening.shown(turns)] == [('user', 'What was it?'), ('assistant', 'Mango.')]
    rig.codex_transcript([('user', 'No handoff here'), ('assistant', 'Right.')])
    assert handoff_opening.raw_opening('codex', path) == ''
    assert handoff_opening.raw_opening('codex', rig.tmp / 'missing.jsonl') == ''
