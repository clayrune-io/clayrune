"""Build one outcome record from Clayrune's own record of a session.

A session is its newest agent-log row plus what the transcript, the review
store, the test runs and the usage store say about it. No model call, and a
value nothing gives is None, never 0. See docs/LEARNING_OUTCOMES.md.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path

from mc import agent_runtime as _agent_runtime
from mc import learning_outcomes_sources as _sources
from mc import learning_outcomes_store as _store
from mc import learning_outcomes_transcripts as _transcripts
from mc import memory as _memory
from mc import off_record as _off_record
from mc.core import _log

_END = {'completed': 'completed', 'idle': 'completed', 'error': 'error',
        'interrupted': 'interrupted', 'stopped': 'interrupted'}


def parse_time(value):
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def session_key(row: dict) -> str:
    return row.get('session_id') or row.get('claude_session_id') or ''


def engine_of(row: dict) -> str:
    return row.get('provider') or 'claude'


def sessions(rows: list) -> tuple:
    """-> (rows to record, {reason: count} of rows left out). One row per
    session, the newest. Off the record (incognito, forgotten) is never read.
    A backfilled row has no Clayrune session behind it."""
    keep, left, seen = [], {'off_record': 0, 'backfill': 0}, set()
    registry = _off_record.snapshot()
    for row in sorted((r for r in rows if isinstance(r, dict)),
                      key=lambda r: str(r.get('ts') or ''), reverse=True):
        key = session_key(row)
        if not key or key in seen:
            continue
        seen.add(key)
        if _off_record.is_off_record(row, registry):
            left['off_record'] += 1
        elif row.get('synthesized') or not row.get('session_id'):
            left['backfill'] += 1
        else:
            keep.append(row)
    return keep, left


class Context:
    """One project's stores, read at most once per pass."""

    def __init__(self, data_dir: Path, project: dict):
        self.data_dir = Path(data_dir)
        self.project = project
        self.project_id = project.get('id', '')
        self.repo = project.get('project_path') or ''
        self._cache: dict = {}

    def _once(self, name, read):
        if name not in self._cache:
            self._cache[name] = read()
        return self._cache[name]

    def reviews(self) -> dict:
        return self._once('reviews', lambda: _sources.reviews(self.data_dir, self.project_id))

    def test_results(self) -> dict:
        return self._once('tests', lambda: _sources.test_results(self.data_dir, self.project_id))

    def commit_shas(self) -> dict:
        return self._once('commits', lambda: _sources.commit_shas(self.data_dir))


def review_facts(ctx: Context, session_id: str) -> dict:
    found = ctx.reviews().get(session_id) or {}
    return {'sent_back': found.get('sent_back'), 'verdict': found.get('verdict'),
            'reason': found.get('reason')}


def _claude_transcript(ctx: Context, csid: str):
    """The transcript of one Claude conversation. The runtime's lookup guesses
    the CLI's folder name from the project path and misses some (a space in the
    path); the id is a UUID, so finding it in any folder is exact."""
    path = _memory._find_transcript_file(ctx.repo, csid) if ctx.repo else None
    if not path and re.fullmatch(r'[0-9a-fA-F-]{32,40}', csid or ''):
        path = next(iter(_agent_runtime._CLAUDE_HOME.glob(f'*/{csid}.jsonl')), None)
    return path


def _claude_paths(ctx: Context, row: dict) -> tuple:
    """-> ([existing transcripts, oldest first], number that are missing)."""
    ids = []
    for csid in list(row.get('claude_session_ids') or []) + [row.get('claude_session_id')]:
        if csid and csid not in ids:
            ids.append(csid)
    paths, missing = [], 0
    for csid in ids:
        path = _claude_transcript(ctx, csid)
        if path:
            paths.append(Path(path))
        else:
            missing += 1
    paths.sort(key=lambda p: os.path.getmtime(p))
    return paths, missing


def _codex_path(ctx: Context, thread: str):
    """The rollout of this thread, if it ran in the project or one of its
    worktrees. The runtime's own lookup wants the cwd to BE the project, which
    an isolated session's never is, and does not see the compressed rollouts
    Codex leaves behind after about a week."""
    if not ctx.repo:
        return None
    path = (_agent_runtime.get_runtime('codex').transcript_path('', thread)
            or _transcripts.compressed_rollout(_agent_runtime._CODEX_HOME, thread))
    if not path:
        return None
    cwd = _transcripts.codex_cwd(Path(path))
    if not cwd:
        return Path(path)
    ran_in = os.path.normcase(os.path.abspath(cwd))
    repo = os.path.normcase(os.path.abspath(ctx.repo))
    return Path(path) if ran_in == repo or ran_in.startswith(repo + os.sep) else None


def transcript_facts(ctx: Context, row: dict) -> tuple:
    """-> (facts, 'read' | 'partial' | 'missing' | 'unsupported'). With any
    transcript missing the counts would be low, so they are all unknown."""
    engine = engine_of(row)
    try:
        if engine == 'claude':
            paths, missing = _claude_paths(ctx, row)
            if not paths:
                return dict(_transcripts.EMPTY), 'missing'
            if missing:
                return dict(_transcripts.EMPTY), 'partial'
            return _transcripts.read_claude(paths), 'read'
        if engine == 'codex':
            thread = row.get('provider_session_id') or row.get('claude_session_id') or ''
            path = _codex_path(ctx, thread) if thread else None
            if not path:
                return dict(_transcripts.EMPTY), 'missing'
            return _transcripts.read_codex(path), 'read'
    except Exception as e:
        _log(f"[learning] transcript of {session_key(row)} unreadable: {e}")
        return dict(_transcripts.EMPTY), 'missing'
    return dict(_transcripts.EMPTY), 'unsupported'


def _agent_type(row: dict):
    if 'character' not in row:
        return None
    character = row.get('character')
    if not character:
        return 'default'
    return character.get('name') if isinstance(character, dict) else str(character)


def _human_messages(ctx: Context, row: dict):
    """Messages a person typed after the first. Unknown for a session that
    started before counting did."""
    since, started = parse_time(_store.since()), parse_time(row.get('started_at'))
    if since is None or started is None or started < since:
        return None
    return _store.human_sends(ctx.project_id, _off_record.ids_of(row))


def _attended(row: dict, humans):
    trigger = row.get('trigger_type')
    if row.get('human_joined') or humans or trigger == 'manual':
        return True
    return False if trigger else None


def _end_state(row: dict) -> str:
    return _END.get(str(row.get('status') or '').lower(), 'unknown')


def build(ctx: Context, row: dict):
    """The record for one agent-log row, or None for a sandboxed session."""
    facts, transcript = transcript_facts(ctx, row)
    if facts.get('sandboxed'):
        return None
    sid = row['session_id']
    humans = _human_messages(ctx, row)
    shas = ctx.commit_shas().get(sid)
    # The log row is rewritten when an idle process is torn down, up to an hour
    # after the last message, so the transcript's own time comes first.
    ended = parse_time(facts.get('last_at')) or parse_time(row.get('ts'))
    record = {
        'type': _store.SESSION,
        'session_id': sid,
        'ids': _off_record.ids_of(row),
        'project': ctx.project_id,
        'engine': engine_of(row),
        'model': row.get('observed_model') or row.get('model') or None,
        'agent_type': _agent_type(row),
        'trigger': row.get('trigger_type') or None,
        'spawner_session': (row.get('dispatched_by_session_id')
                            or row.get('spawned_by_session_id') or None),
        'started_at': row.get('started_at') or None,
        'ended_at': ended.isoformat() if ended else None,
        'activity_at': row.get('ts') or None,
        'end_state': _end_state(row),
        'human_messages': humans,
        'attended': _attended(row, humans),
        'tool_errors': facts.get('tool_errors'),
        'retries': facts.get('retries'),
        'error_signatures': facts.get('error_signatures'),
        'tests_passed_at_end': ctx.test_results().get(sid),
        'tokens_in': facts.get('tokens_in'),
        'tokens_out': facts.get('tokens_out'),
        'commits': None if shas is None else len(shas),
        'landed': _sources.landed(ctx.repo, shas),
        'transcript': transcript,
        'rules_injected': [],
        'rule_arm': 'none',
    }
    record.update(review_facts(ctx, sid))
    return record


def followup(ctx: Context, record: dict) -> dict:
    """The one-week-later line: was the work undone, is it on the branch now."""
    shas = ctx.commit_shas().get(record['session_id'])
    return {'type': _store.FOLLOWUP, 'session_id': record['session_id'],
            'ids': record.get('ids') or [],
            'reverted': _sources.reverted(ctx.repo, shas),
            'landed': _sources.landed(ctx.repo, shas)}
