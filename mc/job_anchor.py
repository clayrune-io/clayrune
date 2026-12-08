"""The chat line a background job leaves behind (MC-1236).

Same path as `mc.test_run_anchor`: the server appends `[background-job:<id>]`
to the owning session's log when the job starts, and
static/js/background-job-thread.js turns it into the job's row. While the job
runs the row is docked above the composer; when it ends the line stays in the
thread. The marker carries only an id.
"""
from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from mc import state
from mc.core import TimestampedLines, _log


def post(job: Mapping[str, Any]) -> bool:
    """True when the line was appended; never raises into job start."""
    try:
        project_id, session_id = job.get('project_id'), job.get('session_id')
        session = state.agent_sessions.get(session_id or '')
        if (not isinstance(session, dict) or project_id == '_incognito'
                or session.get('project_id') != project_id
                or session.get('incognito') or session.get('_codex_unattended_sandbox')):
            return False
        session.setdefault('log_lines', TimestampedLines()).append(
            f'[background-job:{job["job_id"]}]')
        session['last_output_time'] = time.time()
        return True
    except Exception as e:
        _log(f'[job-anchor] posting the chat anchor failed: {e}', flush=True)
        return False
