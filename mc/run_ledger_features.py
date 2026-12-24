"""Plain names for the features in run ledger rows (dac7c0e5).

A row stores the calling function (`mc.memory._condense_plan`), which stays true
when a label here is changed. The Usage report shows the label. A caller without
one is shown by its source name: new code is visible before anybody names it.
"""
from __future__ import annotations

LABELS = {
    'chat': 'Chat',
    'scheduled run': 'Scheduled run',
    'workflow step': 'Workflow step',
    'dispatched agent': 'Dispatched agent',
    'hivemind': 'Hivemind',
    'memory condense': 'Memory: shorten the index',
    'mc.memory._condense_plan': 'Memory: shorten the index',
    'mc.memory._dispatch_condense': 'Memory: shorten the index',
    'mc.memory._run': 'Memory: shorten the index',
    'mc.memory._extract_continuity': 'Memory: project record',
    'mc.memory._checkpoint_worker': 'Memory: notes during a chat',
    'mc.memory._scribe_summarize_text': 'Memory: notes after a chat',
    'mc.memory._scribe_classify_habits': 'Memory: habits',
    'mc.distiller._do_extract_aggregate': 'Learning: look for patterns',
    'mc.distiller._render_skill': 'Learning: write a skill',
    'mc.distiller._render_exploration': 'Learning: write an exploration',
    'mc.distiller._render_preference': 'Learning: write a preference',
    'mc.blueprints.agent_routes._route_dispatch_model': 'Choose the model for a message',
    'mc.vision_bridge._describe_one': 'Describe an image for a chat',
    'mc.blueprints.topics_routes._synthesize': 'Topics: group conversations',
    'mc.blueprints.topics_routes._match_backlog': 'Topics: match backlog items',
    'mc.blueprints.project_routes.generate_project_summary': 'Project summary',
    'mc.blueprints.character_routes._character_model_call_ex': 'Agent type editor',
    'mc.blueprints.guide_routes._guide_runtime_answer': 'Guide answer',
    'mc.blueprints.guide_routes.generate_runtime': 'Guide answer',
    'mc.browser_digest.launder_page': 'Browser page digest',
    'mc.browser_digest.run_laundering_call': 'Browser page digest',
    'mc.desk_engagement_pane_digest._model_json': 'Desk: read engagement',
    'mc.desk_research.run': 'Desk research',
    'mc.desk_connect.classifier.classify': 'Desk connection check',
    'mc.desk_connect.parameter_classifier.classify': 'Desk connection check',
    'mc.mail_launder.claude_mail_transform': 'Mail digest',
    'mc.mail_launder.launder_mail_digest': 'Mail digest',
    'mc.mcp_installer.security_scan': 'MCP server safety scan',
    'mc.cold_review_runner._default_transform': 'Cold review',
    'mc.workflows._run_toolless': 'Workflow step (text only)',
    'mc.allowance_probe.codex_rate_limits_snapshot': 'Codex usage meter read',
    'mc.vendor_usage_days._read_account_usage': 'Codex daily totals read',
    'mc.cli_update._run': 'Engine version check or update',
    'mc.fence_fail_closed.claude_cli_version': 'Engine version check or update',
    'mc.desk_research._claude_guard_supported': 'Engine version check or update',
    'mc.blueprints.agent_routes._read_claude_login_expiry': 'Claude sign-in check',
    'mc.blueprints.agent_routes.agent_auth_login_remote': 'Claude sign-in',
    'mc.blueprints.agent_routes._launch_terminal_for_binary': 'Engine opened in a terminal',
    'mc.cli_health_version.probe': 'Engine version check or update',
    'mc.claude_cli_min_version.installed_version': 'Engine version check or update',
    'mc.blueprints.agent_routes.agent_providers': 'Engine version check or update',
    'mc.chat_engine_switch._ready': 'Engine version check or update',
    'beacon.briefer.generate_brief': 'Project card summary',
    'mc.api_credits_plan._read_auth_status': 'Claude plan check',
}


def label(feature: str) -> str:
    return LABELS.get(feature) or feature
