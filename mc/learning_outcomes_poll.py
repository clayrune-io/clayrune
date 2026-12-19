"""The pass that writes outcome records, run by the health-watch thread.

A chat has no clean end: it can be revived days later. So a session is
recorded once it has been quiet for QUIET_HOURS, and again (a newer line) if
it then gets more work or a review arrives. A week after a session's record,
one followup line says whether its commits were reverted or landed.

Only sessions with activity since the flag was switched on are recorded.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from mc import learning_outcomes as _outcomes
from mc import learning_outcomes_store as _store
from mc import off_record as _off_record
from mc.core import _log

FLAG = 'learning_outcomes_enabled'
QUIET_HOURS = 6
FOLLOWUP_DAYS = 7
MAX_PER_PASS = 25      # transcripts are large; a backlog drains over passes


class OutcomePoll:
    def __init__(self, *, config, load_projects, load_agent_log, data_dir: Path,
                 is_busy):
        self.config = config
        self.load_projects = load_projects
        self.load_agent_log = load_agent_log
        self.data_dir = Path(data_dir)
        self.is_busy = is_busy
        self._sandboxed: set = set()    # (session, ts) already seen to be one

    def check(self, now=None) -> int:
        """Returns the number of lines written."""
        if self.config.get(FLAG) is not True:
            _store.stop_counting()
            return 0
        now = now or datetime.now(timezone.utc)
        since = _outcomes.parse_time(_store.start_counting(now.isoformat()))
        written = 0
        for project in self.load_projects():
            if project.get('_is_incognito_project') or project.get('id') == '_incognito':
                continue
            try:
                written += self._project(project, now, since, MAX_PER_PASS - written)
            except Exception as e:
                _log(f"[learning] outcome pass failed for {project.get('id')}: {e}")
        return written

    def _project(self, project, now, since, budget) -> int:
        ctx = _outcomes.Context(self.data_dir, project)
        pid = ctx.project_id
        have = _store.latest(pid)
        rows, _ = _outcomes.sessions(self.load_agent_log(pid))
        quiet_before = now - timedelta(hours=QUIET_HOURS)
        written = 0
        for row in rows:
            if written >= budget:
                break
            sid = row['session_id']
            ts = _outcomes.parse_time(row.get('ts'))
            if ts is None or ts < since or ts > quiet_before or self.is_busy(sid):
                continue
            old = have.get(sid)
            if old and not self._changed(ctx, row, old[0]):
                continue
            if (sid, row.get('ts')) in self._sandboxed:
                continue
            record = _outcomes.build(ctx, row)
            if record is None:
                self._sandboxed.add((sid, row.get('ts')))
                continue
            last = _outcomes.parse_time(record.get('ended_at'))
            if last and last > quiet_before:
                continue                # the transcript is still moving
            written += self._write(pid, row, record)
        for sid, (record, followup) in have.items():
            if written >= budget:
                break
            ended = _outcomes.parse_time(record.get('ended_at'))
            if followup or ended is None or ended > now - timedelta(days=FOLLOWUP_DAYS):
                continue
            written += self._write(pid, record, _outcomes.followup(ctx, record))
        return written

    @staticmethod
    def _changed(ctx, row, record) -> bool:
        if str(row.get('ts') or '') > str(record.get('activity_at') or ''):
            return True
        facts = _outcomes.review_facts(ctx, row['session_id'])
        return any(facts[k] != record.get(k) for k in facts)

    @staticmethod
    def _write(project_id, subject, line) -> int:
        """`subject` is what the off-record question is asked of, again, at the
        moment of the write."""
        probe = dict(subject, session_id=subject.get('session_id'))

        def still_on_record():
            registry = _off_record.snapshot()
            return (not _off_record.is_off_record(probe, registry)
                    and not any(i in (registry or {}) for i in subject.get('ids') or ()))

        return int(_store.append(project_id, line, allowed=still_on_record))


def build_check(*, config, load_projects, load_agent_log, data_dir) -> OutcomePoll:
    from mc import state

    def is_busy(session_id):
        session = state.agent_sessions.get(session_id)
        return bool(session) and (session.get('status') == 'running'
                                  or bool(session.get('_codex_unattended_sandbox'))
                                  or bool(session.get('incognito')))

    return OutcomePoll(config=config, load_projects=load_projects,
                       load_agent_log=load_agent_log, data_dir=data_dir, is_busy=is_busy)
