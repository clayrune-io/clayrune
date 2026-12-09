"""Project-wide read projection and first-run backfill for MC-1248."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any

from mc import continuity_threads, off_record, project_ledger as ledger
from mc.core import _log
from mc.project_ledger_git import GitEvidence
from mc.project_ledger_sources import delivery_receipts, mail_facts, mail_intents, past_code_deltas


def _continuity(project: dict[str, Any]) -> dict[str, tuple[ledger.Fact, str]]:
    from mc import memory
    current = memory.read_continuity(project, strict=True)
    facts = {}
    for owner, record in current['by_owner'].items():
        # Legacy continuity buckets are character-owned. Multiple chats can
        # share one, so the historical writer is unknown without a live hook.
        for value, line in ledger.continuity_facts(owner, record, None):
            facts[value['source']['id']] = value, line
    return facts


def current_ledger(project_dir: Path, project: dict[str, Any], *,
                   agent_log: list[dict[str, Any]], for_prompt: bool = False) -> dict[str, Any]:
    """Collect current runtime sources for both the API and the lead prompt."""
    from mc import agent_jobs, agent_mail_factory, state
    from mc.agent_mail_store import DB_FILENAME

    project_id = project['id']
    return public_ledger(
        project_dir, project_id, project, agent_log=agent_log,
        live=[row for row in state.agent_sessions.copy().values()
              if row.get('project_id') == project_id],
        active_jobs=frozenset(f"job:{row['job_id']}" for row in agent_jobs.list_open_jobs()
                              if row.get('project_id') == project_id),
        mail_path=agent_mail_factory.default_root() / DB_FILENAME, for_prompt=for_prompt)


def public_ledger(project_dir: Path, project_id: str, project: dict[str, Any], *,
                  agent_log: list[dict[str, Any]], live: list[dict[str, Any]],
                  mail_path: Path, active_jobs: frozenset[str] = frozenset(),
                  for_prompt: bool = False) -> dict[str, Any]:
    registry = off_record.snapshot()
    if registry is None:
        raise OSError('conversation privacy registry unavailable')
    hidden = set(registry)
    for row in agent_log + live:
        if row.get('session_id') and off_record.is_off_record(row, registry=registry):
            hidden.add(row['session_id'])
    current = _continuity(project)
    source_db = project_dir.parent / 'delegation_delivery.sqlite3'
    archive = ledger.Ledger(project_dir, project_id)
    values, evicted, seeded = archive.snapshot()
    usage_path = project_dir.parent / 'usage_breakdown.sqlite'
    sessions = {row['session_id']: row for row in reversed(agent_log) if row.get('session_id')
                and row['session_id'] not in hidden}
    if not seeded:
        deltas = past_code_deltas(usage_path, list(sessions))
        history = [value for row in agent_log if row.get('session_id') not in hidden
                   for value in ledger.dispatch_facts(row, completed=_completed(row),
                                                      code=deltas.get(row.get('session_id') or ''))]
        history.extend(mail_facts(mail_path, project_id))
        history.extend(ledger.backlog_facts(project))
        history.extend(value for value, _ in current.values())
        archive.write((value for value in history if _visible(value, hidden)), backfill=True)
        values, evicted, seeded = archive.snapshot()
    else:
        deltas = past_code_deltas(usage_path, list({sid for value in values
                                  if value['source']['event_type'] == 'child_turn_ended'
                                  and (sid := value['source']['session_id']) and sid not in hidden
                                  and not value['details'].get('tip')}))

    values = [value for value in values if _visible(value, hidden)]
    receipts = delivery_receipts(source_db, project_id)
    git = GitEvidence(str(project.get('project_path') or ''))
    boot = max((v for v in values if v['source']['event_type'] == 'server_restart_observed'),
               key=lambda v: ledger.epoch(v['source']['timestamp']), default=None)
    boot_head = str(boot['details'].get('head') or '') if boot else ''
    releases, git_evicted = git.released(boot_head, include_subject=for_prompt and bool(boot_head))
    if git_evicted:
        _log(f'[project-ledger] {project_id}: Git cap {ledger.MAX_ENTRIES}, omitted {git_evicted} commits', flush=True)

    ended: dict[str | None, float] = defaultdict(float)
    for row in agent_log:
        sid = row.get('session_id')
        if sid and sid not in hidden and row.get('status') in ('idle', 'completed'):
            ended[sid] = max(ended[sid], ledger.epoch(row.get('ts')))
    for value in values:
        source = value['source']
        if source['event_type'] == 'turn_ended':
            sid = source['session_id']
            ended[sid] = max(ended[sid], ledger.epoch(source['timestamp']))
    replied = {v['details'].get('intent_id') for v in values
               if v['source']['event_type'] == 'mail_reply_received'}
    # The send and reply are separate facts. Read the current custody evidence
    # as well so a failed write or retention cannot reopen an active reply.
    replied.update(v['details'].get('intent_id') for v in mail_facts(mail_path, project_id)
                   if v['source']['event_type'] == 'mail_reply_received')
    intents = mail_intents(mail_path, project_id, hidden, include_subject=for_prompt)
    user_turns = {v['source']['session_id']: ledger.epoch(v['source']['timestamp']) for v in values
                  if v['source']['event_type'] == 'user_turn'}
    backlog_heads = ledger.backlog_heads(project)
    blocked_backlog = {str(item['id']) for item in project.get('backlog') or []
                       if isinstance(item, dict) and item.get('id') and item.get('status') == 'blocked'}
    active_sessions = {s['session_id'] for s in live if s.get('session_id')
                       and s.get('status') in ('running', 'in_progress', 'waiting')}
    finished_jobs = {v['source']['id'] for v in values if v['source']['event_type'] == 'job_exited'}
    finished_children = {v['source']['session_id'] for v in values
                         if v['source']['event_type'] == 'child_turn_ended'}
    now = time.time()
    now_iso = datetime.fromtimestamp(now, timezone.utc).isoformat()
    entries: list[dict[str, Any]] = []
    for value in values:
        source, details = value['source'], value['details']
        kind, key, sid = source['event_type'], source['id'], source['session_id']
        status, opened = kind, False
        if kind in ('turn_ended', 'user_turn'):
            continue  # internal disposition evidence, not a project work item
        if kind == 'dispatch_started':
            opened = sid in active_sessions and sid not in finished_children
            status = 'dispatched' if opened else 'dispatch_recorded'
        if kind == 'child_turn_ended':
            receipt, at, parent = receipts.get(key, ('', 0., ''))
            row = sessions.get(sid or '', {})
            code = deltas.get(sid or '', {})
            commits = str(code.get('head_commits') or '') if code.get('status') == 'ok' else ''
            started = ledger.epoch(row.get('started_at')) if key.endswith(':turn:1') else 0.
            if receipt == 'handled':
                status = 'handled'
            elif not details.get('report_only') and git.landed(sid or '', str(details.get('tip') or ''),
                                                               commits=commits, started=started):
                status = 'landed'
            elif not receipt:
                status, opened = 'pending_delivery', True
            elif details.get('report_only'):
                opened = not (at and ended[parent] > at)
                status = 'report_delivered' if opened else 'report_only_complete'
            else:
                opened, status = True, 'finished_not_landed'
        if kind == 'job_started':
            opened = key not in finished_jobs and key in active_jobs
            status = 'job_running' if opened else 'job_start_recorded'
        if kind == 'job_exited':
            receipt, at, owner = receipts.get(key, ('', 0., ''))
            if receipt == 'handled':
                receipt = ''
            opened = not (receipt and at and owner == sid and ended[owner] > at)
            status = ('job_exit_pending_delivery' if not receipt else
                      'job_exit_delivered' if opened else 'job_exit_complete')
        if kind == 'mail_intent_sent':
            intent = intents.get(key, {})
            expires = ledger.epoch(intent.get('expires'))
            if key in replied:
                status = 'mail_answered'
            elif user_turns.get(sid, 0.) > ledger.epoch(source['timestamp']):
                status = 'mail_answered_in_chat'
            elif expires and expires <= now:
                status = 'mail_expired'
            else:
                status, opened = 'waiting_on_owner', True
                if intent.get('subject'):
                    value = {**value, 'details': {**details, 'subject': intent['subject']}}
        if kind == 'backlog_status_changed' and details.get('status') == 'blocked':
            backlog_id = str(details.get('backlog_id'))
            stamp = backlog_heads.get(backlog_id)
            opened = bool(backlog_id in blocked_backlog and stamp
                          and ledger.epoch(stamp) == ledger.epoch(source['timestamp']))
            status = 'backlog_blocked' if opened else kind
        if kind in ('continuity_thread', 'continuity_promise'):
            if key not in current:
                continue
            fresh, line = current[key]
            age_at = (fresh['source']['timestamp'] if kind == 'continuity_thread' else source['timestamp'])
            # Quoted, source-attributed text from the persisted extractor.
            # Keep commands and other text outside the authoritative facts.
            value = {**value, 'details': {**details, 'reported_text': line,
                     'age_seconds': max(0, int(now - ledger.epoch(age_at))),
                     'confirmation_age': continuity_threads.age_label(age_at, now_iso)}}
            opened = True
        entries.append({**value, 'status': status, 'open': opened})

    for value, loaded in releases:
        status = ('shipped_live' if loaded else 'shipped_awaiting_restart') if boot_head else 'restart_baseline_unknown'
        entries.append({**value, 'status': status, 'open': status == 'shipped_awaiting_restart'})
    entries.sort(key=lambda entry: (not entry['open'], -ledger.epoch(entry['source']['timestamp']),
                                    entry['source']['event_type'], entry['source']['id']))
    omitted = max(0, len(entries) - ledger.MAX_ENTRIES)
    if omitted:
        _log(f'[project-ledger] {project_id}: response cap {ledger.MAX_ENTRIES}, omitted {omitted} facts', flush=True)
    return {'project_id': project_id, 'backfilled': seeded, 'max_entries': ledger.MAX_ENTRIES,
            'evicted_entries': evicted, 'omitted_entries': omitted + git_evicted,
            'text_is_untrusted': True, 'entries': entries[:ledger.MAX_ENTRIES]}


def _visible(value: ledger.Fact, hidden: set[str]) -> bool:
    sid = value['source']['session_id']
    parent = value['details'].get('parent_session_id')
    return sid not in hidden and parent not in hidden


def _completed(row: dict[str, Any]) -> bool:
    return row.get('status') in ('completed', 'idle', 'stopped', 'error')
