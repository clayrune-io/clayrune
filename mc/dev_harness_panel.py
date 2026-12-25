"""Read-only facts the basic harness panel shows (DH-M6).

Nothing here writes, runs a command or approves anything. Activation stays in
``dev_harness_routes``; this module only tells a person where they are.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mc.atomic_json import read_text_with_retry
from mc.dev_harness_catalogue import digest
from mc.dev_harness_native_plan import TRACEABILITY, native_losses, read_plan, validate_plan
from mc.dev_harness_policy import lost_protections, resolve_policy
from mc.dev_harness_sources import selected_sources, verify_installation
from mc.dev_harness_store import HarnessStore, StoreError

# What a recipe is usually called on PATH. A project may keep the tool inside its
# own environment instead, so "not found" is a hint, never a verdict.
EXECUTABLES = {
    'pytest': 'pytest', 'vitest': 'vitest', 'ruff': 'ruff', 'eslint': 'eslint',
    'pyright': 'pyright', 'typescript': 'tsc', 'npm-build': 'npm', 'gitleaks': 'gitleaks',
    'bandit': 'bandit', 'semgrep': 'semgrep', 'pip-audit': 'pip-audit', 'npm-audit': 'npm',
    'osv-scanner': 'osv-scanner', 'coverage-python': 'diff-cover',
    'coverage-javascript': 'diff-cover',
}
RUN_LIMIT = 10
_RUN_FIELDS = ('run_id', 'revision', 'status', 'code', 'required', 'warnings',
               'standards_hold', 'measured_evidence_id')


def recent_runs(store: HarnessStore, project_id: str,
                limit: int = RUN_LIMIT) -> tuple[list[dict[str, Any]], int]:
    """Newest first, plus how many stored records could not be trusted."""
    folder = store.project_dir(project_id) / 'integration_runs'
    if not folder.is_dir():
        return [], 0
    found = []
    for path in folder.glob('*.json'):
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    rows, unreadable = [], 0
    for mtime, path in sorted(found, reverse=True):
        if len(rows) >= limit:
            break
        try:
            value = store._read_json(path)
            if (value.get('project_id') != project_id or value.get('run_id') != path.stem
                    or value.get('content_digest') != digest(
                        {k: v for k, v in value.items() if k != 'content_digest'})):
                raise StoreError('Invalid integration record')
        except StoreError:
            unreadable += 1
            continue
        row = {k: value.get(k) for k in _RUN_FIELDS}
        source = value.get('source')
        row['kind'] = source.get('kind') if isinstance(source, dict) else None
        row['at'] = datetime.fromtimestamp(mtime, timezone.utc).isoformat()
        rows.append(row)
    return rows, unreadable


def guidance(store: HarnessStore, project: dict[str, Any], policy: dict[str, Any],
             catalogue: dict[str, Any], pinned: str | None) -> dict[str, Any]:
    """The pinned guidance this policy asks for, and whether it is installed."""
    sources = selected_sources(policy, catalogue)
    installed = None
    folder = store.project_dir(project['id']) / 'installations'
    candidates = [pinned] if pinned else []
    if folder.is_dir():
        candidates += sorted(p.stem for p in folder.glob('*.json') if p.stem != pinned)
    for identity in candidates:
        try:
            if verify_installation(store, project, identity)['lock']['sources'] == sources:
                installed = identity
                break
        except (ValueError, OSError, StoreError, KeyError):
            continue
    return {'selected': [{'name': s['subpath'].removeprefix('skills/'), 'origin': s['origin'],
                          'pin': s['pin'], 'licence': s['licence']} for s in sources],
            'installed_digest': installed}


def tools(policy: dict[str, Any], envelope: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Checkers that could serve the switched-on practices, and whether found.

    Once commands are approved the list is exactly those commands.
    """
    if envelope:
        return [{'id': step['id'], 'recipe_id': step['recipe_id'], 'approved': True,
                 'found': Path(step['launcher'][0]).is_file()}
                for step in envelope['payload']['steps']]
    enabled = {k for k, v in policy['practices'].items() if v['enabled']}
    return [{'id': recipe, 'recipe_id': recipe, 'approved': False,
             'found': shutil.which(executable) is not None}
            for recipe, executable in EXECUTABLES.items() if TRACEABILITY[recipe] & enabled]


def _repo_draft(project: dict[str, Any], catalogue: dict[str, Any]) -> tuple[Any, str | None]:
    if not project.get('project_path'):
        return None, None
    path = Path(project['project_path']) / '.clayrune' / 'dev-harness' / 'policy.json'
    if not path.exists():
        return None, None
    try:
        return resolve_policy(json.loads(read_text_with_retry(path)), catalogue), None
    except (ValueError, OSError, UnicodeError):
        return None, 'The policy file in this project cannot be read'


def overview(store: HarnessStore, project: dict[str, Any],
             catalogue: dict[str, Any]) -> dict[str, Any]:
    """One reading of state for the panel. Drift is reported, not raised."""
    from mc.project_sync import is_git_repo
    root = project.get('project_path')
    folder = bool(root) and Path(str(root)).is_dir()
    snapshot = store._read_snapshot(project['id'])
    envelope = snapshot.get('native_plan') if snapshot else None
    drift = False
    if snapshot and envelope and folder:
        try:
            validate_plan(store, project, snapshot['policy'], envelope)
        except (ValueError, OSError, StoreError, TypeError, KeyError):
            drift = True
    draft, draft_error = _repo_draft(project, catalogue)
    policy = (snapshot['policy'] if snapshot else draft
              or resolve_policy({'profile': 'local-hobby'}, catalogue))
    runs, unreadable = recent_runs(store, project['id'])
    revision = snapshot['revision'] if snapshot else 0
    measured = next((r for r in runs if r['measured_evidence_id'] and r['revision'] == revision), None)
    return {
        'project_id': project['id'], 'revision': revision,
        'mode': snapshot['mode'] if snapshot else None,
        'policy': {k: policy[k] for k in ('profile', 'practices', 'digests')}
                  | {'native_checks': policy.get('native_checks', {})},
        'from_repo_draft': snapshot is None and draft is not None, 'draft_error': draft_error,
        'native_plan_digest': snapshot.get('native_plan_digest') if snapshot else None,
        'commands': {'native_checks': policy.get('native_checks', {}),
                     'steps': envelope['payload']['steps'],
                     'groups': envelope['payload']['groups']} if envelope else None,
        'drift': drift,
        'prerequisites': {'folder': folder, 'git': bool(folder) and is_git_repo(str(root))},
        'guidance': guidance(store, project, policy, catalogue,
                             policy['digests'].get('sources')) if folder else None,
        'tools': tools(policy, envelope),
        'runs': runs, 'unreadable_runs': unreadable,
        'evidence_id': measured['measured_evidence_id'] if measured else None,
    }


def review(store: HarnessStore, project: dict[str, Any], catalogue: dict[str, Any], *,
           draft: Any, mode: str, native_plan_digest: str | None) -> dict[str, Any]:
    """What activating this would drop, so a person can acknowledge each item.

    Same functions the activation itself uses; it writes nothing.
    """
    if mode not in ('off', 'preview', 'enforce'):
        raise ValueError('Invalid mode')
    current = store._read_snapshot(project['id'])
    policy = resolve_policy(draft, catalogue)
    envelope = (read_plan(store, project['id'], native_plan_digest)
                if native_plan_digest is not None else None)
    return {'project_id': project['id'], 'revision': current['revision'] if current else 0,
            'mode': mode,
            'protection_losses': lost_protections(
                current['policy'] if current else None, policy, mode, catalogue),
            'native_losses': native_losses(current, policy, mode, envelope)}
