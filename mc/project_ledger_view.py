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
from mc.project_ledger_sources import delivery_receipts, mail_facts, past_code_deltas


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
                   agent_log: list[dict[str, Any]]) -> dict[str, Any]:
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
        mail_path=agent_mail_factory.default_root() / DB_FILENAME)


def public_ledger(project_dir: Path, project_id: str, project: dict[str, Any], *,
                  agent_log: list[dict[str, Any]], live: list[dict[str, Any]],
                  mail_path: Path, active_jobs: frozenset[str] = frozenset()) -> dict[str, Any]:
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
    if not seeded:
        deltas = past_code_deltas(project_dir.parent / 'usage_breakdown.sqlite',
                                  [row['session_id'] for row in agent_log if row.get('session_id')])
        history = [value for row in agent_log if row.get('session_id') not in hidden
                   for value in ledger.dispatch_facts(row, completed=_completed(row),
                                                      code=deltas.get(row.get('session_id') or ''))]
        history.extend(mail_facts(mail_path, project_id))
        history.extend(ledger.backlog_facts(project))
        history.extend(value for value, _ in current.values())
        archive.write((value for value in history if _visible(value, hidden)), backfill=True)
        values, evicted, seeded = archive.snapshot()

    values = [value for value in values if _visible(value, hidden)]
    receipts = delivery_receipts(source_db, project_id)
    git = GitEvidence(str(project.get('project_path') or ''))
    boot = max((v for v in values if v['source']['event_type'] == 'server_restart_observed'),
               key=lambda v: ledger.epoch(v['source']['timestamp']), default=None)
    boot_head = str(boot['details'].get('head') or '') if boot else ''
    releases, git_evicted = git.released(boot_head)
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
        if kind == 'turn_ended':
            continue  # internal disposition evidence, not a project work item
        if kind == 'dispatch_started':
            opened = sid in active_sessions and sid not in finished_children
            status = 'dispatched' if opened else 'dispatch_recorded'
        if kind == 'child_turn_ended':
            receipt, at, parent = receipts.get(key, ('', 0., ''))
            if receipt == 'handled':
                status = 'handled'
            elif not receipt:
                status, opened = 'pending_delivery', True
            elif details.get('report_only'):
                opened = not (at and ended[parent] > at)
                status = 'report_delivered' if opened else 'report_only_complete'
            else:
                opened = not git.landed(sid or '', str(details.get('tip') or ''))
                status = 'finished_not_landed' if opened else 'landed'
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
            opened = key not in replied
            status = 'waiting_on_owner' if opened else 'mail_answered'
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
