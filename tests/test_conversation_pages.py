import json
import os

import pytest

from mc import off_record
from tests.test_codex_conversation_rail import _write_codex_rollout
from tests.test_conversations_first_page import _transform_text, _write, client
from tests.test_conversation_rollover_lineage import _handoff

RECENT = '/api/project/proj1/conversations'
OLDER = '/api/project/proj1/conversation-pages'


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    from mc import agent_runtime
    from mc.blueprints import agent_routes, conversation_pages_routes
    from mc.conversation_pages import ConversationPages

    marks = {}
    monkeypatch.setattr(off_record, 'snapshot', lambda: marks)
    monkeypatch.setattr(agent_runtime, '_CODEX_HOME', tmp_path / 'codex' / 'sessions')
    monkeypatch.setattr(conversation_pages_routes, 'pages', ConversationPages())
    monkeypatch.setattr(agent_routes, '_conversation_cutover', None)
    return marks


def _page(http, *, cursor=None, limit=2, provider=''):
    query = {'limit': limit, 'provider': provider}
    if cursor:
        query['cursor'] = json.dumps(cursor)
    response = http.get(OLDER, query_string=query)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _native_ids(page):
    return [row['claude_session_id'] or row.get('provider_session_id') or row['mc_session_id']
            for row in page['rows']]


def _codex(tmp_path, project_path, number, mtime, **kwargs):
    thread = f'01a07d6e-cc73-7011-bb97-f2b08136{number:04}'
    rollout = _write_codex_rollout(tmp_path / 'codex' / 'sessions', thread, str(project_path),
                                    [('user', f'Codex planning chat {number}'), ('assistant', 'Done.')],
                                    **kwargs)
    os.utime(rollout, (mtime, mtime))
    return thread


def test_ties_and_activity_changes_keep_snapshot_order(client):
    http, path = client
    for name, activity in [('b', 950_000_000), ('a', 950_000_000), ('c', 950_000_001),
                           ('d', 940_000_000), ('e', 930_000_000)]:
        _write(path, name, activity, f'Planning chat {name}', 'Next step')
    first = _page(http)
    assert _native_ids(first) == ['c', 'a']
    assert first['next_cursor'][:2] == [950_000_000, 'claude:a']
    assert http.get(OLDER, query_string={'apps': '1'}).get_json()['apps'] == ['claude']

    _write(path, 'b', 960_000_000, 'A new message in an older chat', 'Next step')
    _write(path, 'a', 920_000_000, 'The boundary chat was retimed', 'Next step')
    _write(path, 'new', 970_000_000, 'Chat created after the walk started', 'Next step')
    second = _page(http, cursor=first['next_cursor'])
    assert _native_ids(second) == ['b', 'd']
    last = _page(http, cursor=second['next_cursor'])
    assert _native_ids(last) == ['e']
    assert last['next_cursor'] is None
    assert _native_ids(_page(http)) == ['new', 'b']
    assert isinstance(http.get(RECENT).get_json(), list)


def test_mixed_apps_and_codex_filter_including_the_last_page(client, tmp_path):
    http, path = client
    _write(path, 'recent-claude', 950_000_000, 'Claude planning question', 'Next step')
    recent = _codex(tmp_path, path, 1, 940_000_000)
    old = _codex(tmp_path, path, 2, 930_000_000)
    log = tmp_path / 'projects' / 'proj1_agent_log.json'
    log.write_text(json.dumps([{'session_id': 'gemini-chat', 'provider': 'gemini',
                              'task': 'Gemini planning question', 'ts': '2001-01-01T00:00:00+00:00'}]))

    assert http.get(OLDER, query_string={'apps': '1'}).get_json() == {
        'rows': [], 'apps': ['claude', 'codex', 'gemini'], 'next_cursor': None}
    assert _native_ids(_page(http)) == ['gemini-chat', 'recent-claude']
    first = _page(http, provider='codex', limit=1)
    assert _native_ids(first) == [recent]
    end = _page(http, provider='codex', cursor=first['next_cursor'])
    assert _native_ids(end) == [old]
    assert end['next_cursor'] is None
    wrong_provider = http.get(OLDER, query_string={'cursor': json.dumps(first['next_cursor'])})
    assert wrong_provider.status_code == 410


def test_rollovers_and_exclusions_across_pages(client, tmp_path, isolated_history):
    http, path = client
    _write(path, 'lead', 960_000_000, 'First visible chat', 'Next step')
    _write(path, 'head', 940_000_000,
           '=== Prior conversation, started on claude (session middle), handed off here ===\n\n'
           'User: Prior notes\n=== End of prior conversation. ===\n\nContinue the report',
           'The newest draft')
    _write(path, 'middle', 925_000_000,
           '=== Prior conversation, started on claude (session tail), handed off here ===\n\n'
           'User: Original notes\n=== End of prior conversation. ===\n\nKeep writing',
           'The second draft')
    _write(path, 'tail', 920_000_000, 'Start writing a report', 'The first draft')
    for name, text in [('oneshot', _transform_text()), ('auth-probe', 'ok'),
                       ('incognito', 'An off-record conversation'),
                       ('forgotten', 'A forgotten conversation'),
                       ('worker', 'A helper dispatched by a parent')]:
        _write(path, name, 970_000_000, text)
    isolated_history['incognito'] = 1
    helper = _codex(tmp_path, path, 3, 970_000_000, source={'subagent': 'review'})
    log = tmp_path / 'projects' / 'proj1_agent_log.json'
    log.write_text(json.dumps([
        {'session_id': 'forgotten-mc', 'claude_session_id': 'forgotten', 'off_record': True},
        {'session_id': 'worker-mc', 'claude_session_id': 'worker',
         'dispatched_by_session_id': 'parent', 'source': 'agent'},
    ]))
    _write(path, 'last', 910_000_000, 'The last visible chat', 'Next step')

    first = _page(http, limit=1)
    second = _page(http, cursor=first['next_cursor'], limit=1)
    last = _page(http, cursor=second['next_cursor'], limit=1)
    ids = _native_ids(first) + _native_ids(second) + _native_ids(last)
    assert helper not in ids
    assert ids == ['lead', 'head', 'last']
    assert second['rows'][0]['rolled_from'] == ['tail', 'middle']
    assert last['next_cursor'] is None


def test_privacy_is_checked_again_for_an_existing_cursor(client, isolated_history):
    http, path = client
    for i in range(3):
        _write(path, f'chat-{i}', 950_000_000 + i, f'Visible conversation {i}', 'Next step')
    first = _page(http, limit=1)
    isolated_history['chat-1'] = 1
    last = _page(http, cursor=first['next_cursor'])
    assert _native_ids(last) == ['chat-0']
    assert last['next_cursor'] is None


def test_legacy_rollover_uses_tail_and_only_hydrates_the_requested_rows(client, monkeypatch):
    from mc.agent_runtime import ClaudeRuntime

    http, path = client
    _write(path, 'older-link', 930_000_000, 'Write a report', 'The final turn of the old chat')
    _write(path, 'latest-link', 950_000_000,
           _handoff('User: The final turn of the old chat') + '\n\nExpand the report', 'The latest edit')
    for i in range(10):
        _write(path, f'older-{i}', 910_000_000 - i, f'Another conversation {i}', 'Next step')
    reads = []
    original = ClaudeRuntime._session_row

    def track(runtime, file, mtime, size):
        reads.append(file.stem)
        return original(runtime, file, mtime, size)

    monkeypatch.setattr(ClaudeRuntime, '_session_row', track)
    first = _page(http, limit=1, provider='claude')
    assert _native_ids(first) == ['latest-link']
    assert first['rows'][0]['rolled_from'] == ['older-link']
    assert set(reads) == {'latest-link', 'older-link', 'older-0'}
    second = _page(http, cursor=first['next_cursor'], provider='claude')
    assert _native_ids(second) == ['older-0', 'older-1']


def test_bad_cursor_and_read_error_return_explicit_status(client, monkeypatch):
    http, _ = client
    assert http.get(OLDER, query_string={'cursor': '[NaN, "id", "token"]'}).status_code == 400
    from mc.blueprints import conversation_pages_routes

    def fail(*args, **kwargs):
        raise OSError('history temporarily unavailable')

    monkeypatch.setattr(conversation_pages_routes, '_candidate_rows', fail)
    assert http.get(OLDER).status_code == 500


def test_a_chat_moved_to_its_own_thread_is_listed_and_an_agent_run_is_not(client, tmp_path):
    http, path = client
    names = ['moved', 'joined', 'worker']
    for i, name in enumerate(names):
        _write(path, name, 950_000_000 - i, f'Planning conversation {name}', 'Next step')
    log = tmp_path / 'projects' / 'proj1_agent_log.json'
    log.write_text(json.dumps([
        {'session_id': f'{name}-mc', 'claude_session_id': name, 'dispatched_by_session_id': 'parent',
         'trigger_type': trigger, 'source': source, 'human_joined': joined,
         'character': {'name': 'dave', 'scope': 'global'}}
        for name, trigger, source, joined in [('moved', 'manual', 'split-send', False),
                                              ('joined', 'dispatch', 'agent', True),
                                              ('worker', 'dispatch', 'agent', False)]]))
    assert _native_ids(_page(http, limit=10)) == ['moved', 'joined']
