"""What Clayrune's other stores say about one session: the merge review, the
reported test runs, the commits it made and whether they landed.

All read only, straight from the files, so the report tool works without a
server. Anything that cannot be read is None.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import mc.project_sync as _sync
from mc.core import _log
from mc.merge_review_gate import BRANCH_PREFIX, CHANGES_REQUESTED, VERDICTS

_PASSED_FAILED = ('passed', 'failed')


def reviews(data_dir: Path, project_id: str) -> dict:
    """{session_id: {'sent_back', 'verdict', 'reason'}} from the review store."""
    path = Path(data_dir) / 'merge_reviews' / f'{project_id}.json'
    try:
        records = json.loads(path.read_text(encoding='utf-8')).get('records') or {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as e:
        _log(f'[learning] review store for {project_id} unreadable: {e}')
        return {}
    out: dict = {}
    for rec in sorted((r for r in records.values() if isinstance(r, dict)),
                      key=lambda r: str(r.get('at') or '')):
        branch = str(rec.get('branch') or '')
        verdict = rec.get('verdict')
        if not branch.startswith(BRANCH_PREFIX) or verdict not in VERDICTS:
            continue
        entry = out.setdefault(branch[len(BRANCH_PREFIX):], {'sent_back': 0})
        count = rec.get('sent_back_count')
        if not isinstance(count, int):
            count = 1 if verdict == CHANGES_REQUESTED else 0
        entry['sent_back'] += count
        entry['verdict'] = verdict
        entry['reason'] = rec.get('reason')
    return out


def test_results(data_dir: Path, project_id: str) -> dict:
    """{session_id: bool} -- did the session's newest test run pass. A newest
    run that was lost or never finished leaves the session unknown: an earlier
    pass says nothing about how it ended."""
    folder = Path(data_dir) / 'test_runs' / hashlib.sha256(project_id.encode()).hexdigest()
    last: dict = {}
    if not folder.is_dir():
        return {}
    for path in folder.glob('*.json'):
        try:
            snap = json.loads(path.read_text(encoding='utf-8'))['snapshot']
            owner, state = snap.get('owner_session_id'), snap.get('state')
            if not owner:
                continue
            # A suite's own result outranks its children's.
            rank = (snap.get('parent_run_id') is None, float(snap.get('created_at') or 0))
        except (OSError, ValueError, KeyError, TypeError):
            continue        # a .tmp race or a damaged run says nothing
        if owner not in last or rank > last[owner][0]:
            last[owner] = (rank, state)
    return {sid: state == 'passed' for sid, (_, state) in last.items()
            if state in _PASSED_FAILED}


def commit_shas(data_dir: Path) -> dict:
    """{session_id: [sha]} for sessions whose commits could be attributed (an
    isolated worktree). A session that is not here has an unknown count."""
    path = Path(data_dir) / 'usage_breakdown.sqlite'
    if not path.is_file():
        return {}
    try:
        db = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True, timeout=5)
        try:
            rows = db.execute("SELECT session_id, head_commits FROM code_delta "
                              "WHERE status='ok'").fetchall()
        finally:
            db.close()
    except sqlite3.Error as e:
        _log(f'[learning] commit counts unreadable: {e}')
        return {}
    return {sid: [s for s in str(heads or '').split(',') if s] for sid, heads in rows}


def landed(repo: str, shas: list | None):
    """True when every commit is on the checkout's current branch, False when
    one is not, None when there is nothing to check or git cannot say."""
    if not repo or not shas:
        return None
    for sha in shas:
        ok, _ = _sync.git_run(repo, ['cat-file', '-e', f'{sha}^{{commit}}'], timeout=10)
        if not ok:
            return None
        ok, _ = _sync.git_run(repo, ['merge-base', '--is-ancestor', sha, 'HEAD'], timeout=10)
        if not ok:
            return False
    return True


def reverted(repo: str, shas: list | None):
    """True when `git revert` of one of these commits is on the branch."""
    if not repo or not shas:
        return None
    for sha in shas:
        ok, out = _sync.git_run(repo, ['log', '-1', '--format=%H',
                                       f'--grep=This reverts commit {sha}', 'HEAD'], timeout=20)
        if not ok:
            return None
        if out.strip():
            return True
    return False
