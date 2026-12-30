"""Per-launch "this Claude child is unattended" marker (backlog dc480ad3, MC-1040).

steward/fence.py arms an unattended session by asking the server for the
session's trigger_type (GET /api/session/trigger-type). When that lookup
returns nothing (server down or restarting, or the session unknown to it) the
hook used to exit 0 and the child ran UNFENCED. This module closes that window
without a lookup: every Claude spawn site passes `env=launch_env(<the
session's trigger_type>)`, and the hook falls back to the marker only when the
lookup came back empty. When the lookup succeeds the lookup still wins, so a
human "I am here" re-stamp to 'manual' keeps working.

One helper, called at each spawn site. Respawn / follow-up / revive sites must
pass the session's STORED trigger_type (the one the lookup would return), never
recompute it from the caller's hints.

The same env also carries CLAUDE_CODE_RETRY_WATCHDOG=1 for an unattended
trigger_type, so a 429 makes the CLI wait out the usage limit (a
`system/api_retry` event every ~30 s) instead of ending the run in ~1 s; see
`launch_env`. One env per spawn site -- never a second `env=`.

`UNATTENDED_TRIGGER_TYPES` mirrors `steward.fence._UNATTENDED_TRIGGER_TYPES`;
tests/test_launch_marker.py pins the two together.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional

from mc.provider_env_scope import scope_claude_env
from mc import claude_resume_snapshot, state
from mc import retry_budgets
from mc.utf8_stdio import with_utf8_stdio

# Read by steward/fence.py `_should_arm_for_unattended_trigger` (the hook runs in
# the Claude child's environment, so this is the one channel that needs no server).
LAUNCH_MARKER_ENV = 'CLAYRUNE_LAUNCHED_UNATTENDED'

# Claude Code: on a 429/529 keep the process alive and retry (up to 300x, no
# extra requests) instead of exiting. Wanted for unattended runs (nobody is
# there to re-send); not for an attended chat, which wants the error now.
RETRY_WATCHDOG_ENV = 'CLAUDE_CODE_RETRY_WATCHDOG'

# Claude Code 2.1.348+: with this set, `claude -p` restores a damaged
# ~/.claude.json from its newest good backup instead of exiting. Without it one
# corrupt file stops every unattended launch until a human repairs it (three
# .claude.json.corrupted.* copies in ~/.claude/backups, 2026-06). Unattended
# only, like the watchdog; never over an operator's own value. Approved by Ron
# 2026-12-16 (competitor watch adoption).
RESTORE_CONFIG_ENV = 'CLAUDE_CODE_RESTORE_CONFIG_FROM_BACKUP'

UNATTENDED_TRIGGER_TYPES = frozenset({
    'schedule', 'workflow', 'dispatch', 'hivemind_orchestrator', 'hivemind_worker',
    'hivemind_reviewer',
})


def _fence_enabled() -> bool:
    # Same switch GET /api/session/trigger-type reports to the hook.
    try:
        from mc import state
        return bool(state.CONFIG.get('fence_unattended_enabled', True))
    except Exception:
        return True


def launch_env(trigger_type: Optional[str],
               base: Optional[Dict[str, str]] = None, *,
               session: Optional[dict] = None) -> Dict[str, str]:
    """Environment for a Claude child: a copy of `base` (default: the server's
    environ) with the marker set when `trigger_type` arms the fence, and
    REMOVED otherwise.

    The removal matters: a server started from an agent's shell inherits the
    marker, and every attended chat it spawned would then carry it. Attended
    sessions must stay unfenced.

    Also drops ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN that were saved under a
    non-claude provider (mc/provider_env_scope.py), so a Goose/Aider/Qwen key
    cannot move a Claude run off the subscription plan.
    """
    env = dict(scope_claude_env(dict(os.environ if base is None else base)))
    unattended = (trigger_type or '') in UNATTENDED_TRIGGER_TYPES
    if unattended and _fence_enabled():
        env[LAUNCH_MARKER_ENV] = '1'
    else:
        env.pop(LAUNCH_MARKER_ENV, None)
    if unattended and not (env.get(RETRY_WATCHDOG_ENV) or '').strip():
        env[RETRY_WATCHDOG_ENV] = '1'
    if unattended and not (env.get(RESTORE_CONFIG_ENV) or '').strip():
        env[RESTORE_CONFIG_ENV] = '1'
    env = retry_budgets.apply_env('claude', trigger_type, env, state.CONFIG)
    if session is not None:
        from mc.api_credits_session import env_for_session
        env = env_for_session(session, env)
    return with_utf8_stdio(env)


def launch_cmd(cmd: List[str], trigger_type: Optional[str],
               cwd: Optional[str] = None, *,
               session: Optional[dict] = None, project: Optional[Mapping[str, Any]] = None,
               incognito: bool = False, task: Optional[str] = None) -> List[str]:
    """`cmd` as Popen should receive it. Called at every Claude spawn site next
    to `launch_env`, with the same `trigger_type` and `session`.

    Attended project launches can add native account connectors. Unattended:
    the fence self-test runs first and a failure raises, refusing the launch;
    on a CLI that supports `onFailure` the `--settings` file is swapped for one
    whose fence entry blocks when the hook cannot run. `cwd` is the child's
    working directory (pass the Popen `cwd=`). See mc/fence_fail_closed.py.

    A Desk-launched `session` also gets peer messages refused, whatever the
    fence switch says, and last so it merges into the file the step above chose
    (mc/desk_peer_fence.py)."""
    if project is not None:
        from mc import claude_account_connectors
        current = session or {}
        cmd = claude_account_connectors.launch_args(
            cmd, trigger_type, project, incognito=incognito or bool(current.get('incognito')),
            task=task if task is not None else current.get('task'))
    cmd = claude_resume_snapshot.launch_args(cmd, state.CONFIG)
    if (trigger_type or '') in UNATTENDED_TRIGGER_TYPES and _fence_enabled():
        from mc import fence_fail_closed
        cmd = fence_fail_closed.launch_cmd(cmd, trigger_type, cwd)
    from mc import desk_peer_fence
    return desk_peer_fence.launch_cmd(cmd, session)
