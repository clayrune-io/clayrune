"""Each agent-log row keeps its own engine, whatever the log's last entry ran on."""
from mc.blueprints import agent_routes as ar


def test_rows_keep_their_own_provider():
    log = [
        dict(session_id='cx', provider='codex', provider_session_id='rollout-1', task='Build', ts='2026-01-01T00:00:00Z'),
        dict(session_id='other', provider='Other-CLI', task='Look', ts='2026-01-01T00:01:00Z'),
        dict(session_id='cl', provider='claude', claude_session_id='c-1', task='Chat', ts='2026-01-01T00:02:00Z'),
        dict(session_id='starting', provider='claude', task='Chat', ts='2026-01-01T00:03:00Z'),
    ]
    rows = {r['mc_session_id']: r for r in ar._non_claude_conversation_rows('row-provider-fixture', {}, 10, agent_log=log)}
    assert {sid: (r['provider'], r['resume_mode']) for sid, r in rows.items()} == {
        'cx': ('codex', 'live'), 'other': ('other-cli', 'readonly')}
