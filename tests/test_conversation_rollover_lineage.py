"""Channel/Conversations list after a restart (Ron, 2026-09-24): Dave's list
showed one rolled-over chat as many rows, and most rows were labelled
"=== Prior conversation, sta..." instead of Ron's own message.

Root causes pinned here (the third, the scheduled-run drop, is client-side and
lives in tools/smoke/conversation-persona-filter.mjs):

  #2 duplicates — auto-fresh / mid-task rollover continues ONE chat in a NEW
     claude transcript and recorded no link, so the restart backfill gave the
     old transcript its own agent-log row and it listed as its own chat.
     `_rollover_lineage` now links successor → predecessor (native id in the
     handoff header; legacy handoffs by their replayed final turn) and both
     /conversations and /agent/log collapse the chain onto its head.
  #3 labels — `strip_injected_preamble` stripped only bracketed markers; the
     handoff block, the per-turn STANDING POSITIONS / RELEVANT MEMORY block,
     the REPLY SHAPE tail and the mid-task rollover state all survived into
     the label.
"""
import json
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import agent_runtime as art  # noqa: E402
from mc.behavior_tail import _TAIL_COMPACT, _TAIL_TEXT  # noqa: E402
from mc.midturn_rollover import ROLL_MESSAGE  # noqa: E402

HDR_LEGACY = '=== Prior conversation, started on claude, handed off here ==='
STALE = ('--- RUNNING CODE IS OLD ---\nThe running server started at 21e31f55 and the checkout '
         'is now at a172f589: 3 server-side commits not live until a restart. Do not report merged '
         'server changes as live, and do not verify them against the running server.')
LEDGER = ('--- NEGATION LEDGER (decisions already made — a slug here means the full ruling '
          'exists; check it before re-proposing) ---\nx  Change the title — declined 2026-11-06  [title]')


def _handoff(body, native_id=None):
    hdr = (f'=== Prior conversation, started on claude (session {native_id}), handed off here ==='
           if native_id else HDR_LEGACY)
    return f'{hdr}\n\n{body}\n\n{art.HANDOFF_FOOTER}'


# ── #3: labels come from Ron's message, not MC's injected blocks ─────────────

def test_strip_removes_handoff_block_and_keeps_the_message():
    text = _handoff('User: earlier ask\n\nAssistant: earlier reply') + '\n\nmission_control BUG: list is wrong'
    assert art.strip_injected_preamble(text) == 'mission_control BUG: list is wrong'


def test_strip_is_greedy_to_the_last_footer_when_a_handoff_quotes_one():
    inner = _handoff('User: first\n\nAssistant: ok')
    text = _handoff('User: ' + inner + '\n\nAssistant: fine') + '\n\nreal message'
    assert art.strip_injected_preamble(text) == 'real message'


def test_strip_removes_per_turn_memory_and_reply_shape_blocks():
    text = ('--- STANDING POSITIONS (already decided) ---\n  • SPLIT-BY-LIFESPAN: ...\n\n'
            '--- RELEVANT MEMORY (re-surfaced for this message) ---\n  • [naming.md] mascot\n\n'
            'give me the SSH installation command for windows PS\n\n'
            '--- REPLY SHAPE (binding) ---')
    out = art.strip_injected_preamble(text)
    assert out.startswith('give me the SSH installation command for windows PS'), out


def test_strip_removes_mid_task_rollover_state_and_roll_message():
    text = ('=== Mid-task rollover state ===\n--- Original task ---\nfix it\n'
            '=== End of mid-task rollover state ===\n\n' + ROLL_MESSAGE)
    assert art.strip_injected_preamble(text) == ''


def test_strip_leaves_a_plain_message_alone():
    msg = 'ok, another try, what model are you running now?'
    assert art.strip_injected_preamble(msg) == msg


@pytest.mark.parametrize('tail', [_TAIL_COMPACT, _TAIL_TEXT])
@pytest.mark.parametrize('newline', ['\n', '\r\n'])
def test_strip_peels_exact_stale_ledger_and_reply_shape_blocks(tail, newline):
    # A user can begin immediately after the last emitted line, and may use a heading.
    message = '--- RUNNING CODE IS OLD ---\nPlease keep my heading and every following line.\n\nLast paragraph.'
    raw = f'{STALE}\n\n{LEDGER}\n\n{tail}\n{message}'.replace('\n', newline)
    assert art.strip_injected_preamble(raw) == message.replace('\n', newline)
    assert art.strip_injected_preamble(f'Here is a quote:\n\n{raw}') == f'Here is a quote:\n\n{raw}'


@pytest.mark.parametrize('notice', [STALE, LEDGER, _TAIL_COMPACT])
def test_unrecognized_notice_body_keeps_user_heading(notice):
    message = notice.split('\n', 1)[0] + '\nI wrote this heading.'
    assert art.strip_injected_preamble(message) == message


def test_only_known_clipped_preview_can_drop_a_partial_reply_shape():
    clipped = f'{STALE}\n\n{_TAIL_TEXT}'[:300]
    assert art.strip_injected_preamble(clipped).startswith('--- REPLY SHAPE')
    assert art.strip_injected_preamble(clipped, clipped=True) == ''
    assert art.strip_injected_preamble(f'{clipped}\nMy text', clipped=True).endswith('\nMy text')


LEGACY_WAITING = ('=== Still waiting on 1 dispatched session(s) '
                  '— do not re-dispatch these, they will notify back when done ===\n'
                  '- c78550863fc0 (running): First line')
MID_TASK = ('=== Mid-task rollover state ===\n--- Original task ---\nfix it\n'
            '=== End of mid-task rollover state ===\n\n' + ROLL_MESSAGE)


def test_strip_legacy_waiting_task_before_mid_task_state():
    first_task = ('First line\n\nA later task paragraph.' + 'x' * 200)[:200]
    waiting = LEGACY_WAITING.replace('1 dispatched', '2 dispatched')
    text = (f'{waiting.removesuffix("First line")}{first_task}\n'
            f'- cd50eb7f5079 (running): Second task\n\n{MID_TASK}')
    assert art.strip_injected_preamble(text) == ''


def test_strip_legacy_waiting_task_before_user_message():
    text = f'{LEGACY_WAITING}\nSecond line of the task.\n\nPlease keep my message.'
    assert art.strip_injected_preamble(text) == 'Please keep my message.'


def test_legacy_waiting_task_can_contain_equals_headings():
    text = f'{LEGACY_WAITING}\n=== Run these checks ===\nCompare results.\n\n{MID_TASK}'
    assert art.strip_injected_preamble(text) == ''


def test_user_message_can_contain_equals_headings():
    message = '=== My next steps ===\nPlease keep this.\n\n=== Another heading ==='
    text = f'{LEGACY_WAITING}\nSecond line of the task.\n\n{message}'
    assert art.strip_injected_preamble(text) == message


def test_new_handoff_formats_task_on_one_line_and_keeps_user_message(monkeypatch):
    from mc.blueprints import agent_routes as ar

    monkeypatch.setattr(ar, '_build_handoff_context', lambda *a, **k: ('PRIOR', {}))
    monkeypatch.setattr(ar._mail_rollover, 'expect', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_in_flight_children', lambda *a: [
        {'session_id': 'c78550863fc0', 'status': 'running',
         'task': 'First line\r\n=== Inside the task ===\nLast line'},
    ])
    handoff, _, _ = ar._auto_fresh_handoff(
        '.', 'codex', 'old', 'p1', 'parent', reason='tokens', detail=200000)
    section = handoff.split('PRIOR\n\n', 1)[1]
    assert section.splitlines()[1] == (
        '- c78550863fc0 (running): First line === Inside the task === Last line')
    message = f'=== My message ===\nI quoted this block myself.\n\n{MID_TASK}'
    assert art.strip_injected_preamble(f'{section}\n\n{message}') == message


def test_handoff_lineage_reads_both_header_forms():
    assert art.handoff_lineage(_handoff('User: a', native_id='abc-123'))[:2] == ('claude', 'abc-123')
    prov, nid, body = art.handoff_lineage(_handoff('User: a\n\nAssistant: b'))
    assert (prov, nid) == ('claude', '') and body.strip() == 'User: a\n\nAssistant: b'
    assert art.handoff_lineage('just a message') is None


# ── #2: lineage links a rollover's transcripts into one chain ───────────────

def _row(sid, mtime, **kw):
    return {'session_id': sid, 'mtime': mtime, **kw}


def test_lineage_by_explicit_native_id_and_chain_head():
    from mc.blueprints.agent_routes import _rollover_lineage
    rows = [_row('A', 1), _row('B', 2, handoff={'provider': 'claude', 'native_id': 'A', 'body_tail': ''}),
            _row('C', 3, handoff={'provider': 'claude', 'native_id': 'B', 'body_tail': ''})]
    assert _rollover_lineage(rows) == {'A': 'C', 'B': 'C'}


def test_legacy_handoff_matched_by_replayed_final_turn():
    from mc.blueprints.agent_routes import _rollover_lineage
    tail = art.lineage_tail('Assistant: the 44-row backlog table')
    rows = [_row('OLD', 1, last_turn_tail=tail),
            _row('OTHER', 1, last_turn_tail=art.lineage_tail('Assistant: unrelated')),
            _row('NEW', 2, handoff={'provider': 'claude', 'native_id': '',
                                    'body_tail': art.lineage_tail('User: x\n\nAssistant: the 44-row backlog table')})]
    assert _rollover_lineage(rows) == {'OLD': 'NEW'}


def test_legacy_match_never_links_to_a_newer_transcript():
    from mc.blueprints.agent_routes import _rollover_lineage
    tail = art.lineage_tail('Assistant: done')
    rows = [_row('NEWER', 5, last_turn_tail=tail),
            _row('SUCC', 2, handoff={'provider': 'claude', 'native_id': '', 'body_tail': tail})]
    assert _rollover_lineage(rows) == {}


# ── route level: one row per chain, real labels ─────────────────────────────

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('MC_REMOTE_ENABLED', '0')
    import server  # noqa: F401
    from mc import state as mc_state
    from mc.blueprints import agent_routes as ar
    from mc.blueprints import local_auth as la

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    data_dir = tmp_path / 'projects'
    data_dir.mkdir()
    monkeypatch.setattr(ar, 'DATA_DIR', data_dir)
    monkeypatch.setattr(art, '_CLAUDE_HOME', tmp_path / '.claude_home' / 'projects')
    art._SESSION_ROW_CACHE.clear()
    project_path = tmp_path / 'proj1'
    project_path.mkdir()
    monkeypatch.setattr(ar, 'load_project', lambda pid: (
        {'id': pid, 'project_path': str(project_path)} if pid == 'proj1' else None))
    log = []
    monkeypatch.setattr(ar, '_load_agent_log', lambda pid, **_kw: [dict(e) for e in log])
    sess_snapshot = dict(mc_state.agent_sessions)
    mc_state.agent_sessions.clear()
    server.app.config['TESTING'] = True
    try:
        yield server.app.test_client(), project_path, log
    finally:
        mc_state.agent_sessions.clear()
        mc_state.agent_sessions.update(sess_snapshot)
        art._SESSION_ROW_CACHE.clear()


def _write(project_path, sid, mtime, turns):
    """turns: [(role, text)] as a real claude transcript."""
    d = art._CLAUDE_HOME / art.ClaudeRuntime()._encode_project_path(str(project_path))
    d.mkdir(parents=True, exist_ok=True)
    f = d / f'{sid}.jsonl'
    lines = []
    for role, text in turns:
        if role == 'user':
            lines.append({'type': 'user', 'message': {'role': 'user', 'content': text}})
        else:
            lines.append({'type': 'assistant', 'message': {'role': 'assistant',
                                                           'content': [{'type': 'text', 'text': text}]}})
    f.write_text('\n'.join(json.dumps(x) for x in lines), encoding='utf-8')
    os.utime(f, (mtime, mtime))


def _rolled_pair(project_path, legacy):
    _write(project_path, 'pred', 1_000_000_000,
           [('user', 'Few things about the channel list'), ('assistant', 'Here is the 44-row table')])
    handoff = _handoff('User: Few things about the channel list\n\nAssistant: Here is the 44-row table',
                       native_id=None if legacy else 'pred')
    _write(project_path, 'head', 1_000_000_100,
           [('user', handoff + '\n\n' + ROLL_MESSAGE), ('assistant', 'continuing'),
            ('user', 'give me the SSH command')])


@pytest.mark.parametrize('legacy', [False, True])
def test_conversations_lists_a_rolled_chat_once_with_real_labels(client, legacy):
    test_client, project_path, _log = client
    _rolled_pair(project_path, legacy)
    rows = test_client.get('/api/project/proj1/conversations?limit=50').get_json()
    sids = [r['claude_session_id'] for r in rows]
    assert sids.count('head') == 1 and 'pred' not in sids, sids
    head = next(r for r in rows if r['claude_session_id'] == 'head')
    assert head['rolled_from'] == ['pred']
    assert head['first_user'] == 'Few things about the channel list'
    assert head['last_user'] == 'give me the SSH command'
    assert not head['label'].startswith('===')


def test_classic_list_strips_stale_and_compact_shape_before_clipping_label(client):
    test_client, project_path, log = client
    prompt = f'{STALE}\n\n{_TAIL_COMPACT}\n\nReview the installer changes'
    _write(project_path, 'notice-label', 1_000_000_000, [
        ('user', prompt), ('assistant', 'Ready'),
        ('user', _TAIL_COMPACT + '\n\n[dispatched agent finished] callback text'),
        ('user', '[build_check.py, started by you] completed successfully.'),
    ])
    log.append({'session_id': 'fallback', 'provider': 'gemini', 'task': prompt})
    log.append({'session_id': 'clipped', 'synthesized': True, 'task': f'{STALE}\n\n{_TAIL_TEXT}'[:300]})
    conversations = test_client.get('/api/project/proj1/conversations?limit=50').get_json()
    assert next(r for r in conversations if r['claude_session_id'] == 'notice-label')['label'] == 'Review the installer changes'
    listed = test_client.get('/api/project/proj1/agent/log?view=list').get_json()
    assert next(r for r in listed if r['session_id'] == 'fallback')['first_user'] == 'Review the installer changes'
    assert next(r for r in listed if r['session_id'] == 'clipped')['first_user'] == ''


def test_agent_log_marks_the_older_link_and_labels_rows(client):
    test_client, project_path, log = client
    _rolled_pair(project_path, legacy=True)
    log += [{'session_id': 'm1', 'claude_session_id': 'pred', 'task': 'Few things', 'ts': '2026-09-22T00:00:00Z'},
            {'session_id': 'm2', 'claude_session_id': 'head', 'synthesized': True,
             'task': HDR_LEGACY + '\n...', 'ts': '2026-09-23T00:00:00Z'}]
    rows = {e['claude_session_id']: e for e in test_client.get('/api/project/proj1/agent/log').get_json()}
    assert rows['pred'].get('rolled_into') == 'head'
    assert 'rolled_into' not in rows['head']
    assert rows['head']['last_user'] == 'give me the SSH command'
    assert rows['head']['first_user'] == 'Few things about the channel list'


def test_agent_log_keeps_an_older_link_whose_head_has_no_row(client):
    """Hiding a predecessor whose head nothing lists would make the chat vanish."""
    test_client, project_path, log = client
    _rolled_pair(project_path, legacy=False)
    log += [{'session_id': 'm1', 'claude_session_id': 'pred', 'task': 'Few things', 'ts': '2026-09-22T00:00:00Z'}]
    rows = {e['claude_session_id']: e for e in test_client.get('/api/project/proj1/agent/log').get_json()}
    assert 'rolled_into' not in rows['pred']
