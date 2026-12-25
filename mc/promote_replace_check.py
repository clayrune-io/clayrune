"""ML33: does promoting this artifact replace a skill it did not come from?

`POST /api/distiller/promote` used to install with ``overwrite=True`` under a
name the model chose, so a proposal that happened to be named like a
hand-written or built-in skill replaced it, with no backup and nothing in the
response to say so.

The rule here: an install may overwrite without asking only the artifact's own
earlier install, which is the skill carrying the same
``extraction_fingerprint_exact``. Any other skill under that name is a
conflict. The route answers 409 with the skill's name and scope and installs
nothing; the person can then send ``replace_existing: true`` to go ahead.

This module only reads. It decides nothing about WHO is asking: the route runs
its unattended-caller check and its passcode check before it calls
:func:`decide`, and those are untouched. Nothing here may be called before
them.
"""
from __future__ import annotations

from typing import Any

from mc import skills as _skills

CONFLICT = 'existing_skill'


def _installed(scope: str, name: str, project_path: str | None,
               project_id: str | None) -> dict[str, Any] | None:
    """The readable skill at the install target, or ``None``."""
    if _skills.validate_name(name):
        return None  # write_skill refuses the name itself, as it always has
    return _skills.read_skill(scope, name, project_path=project_path,
                              project_id=project_id, include_body=False)


def _same_pattern(rec: dict[str, Any], artifact_exact: str) -> bool:
    """True when the installed skill is this artifact's own earlier install.

    Two empty fingerprints are not a match: a hand-written skill has none, and
    an artifact without one cannot prove where it came from.
    """
    theirs = str((rec.get('frontmatter') or {}).get(
        'extraction_fingerprint_exact') or '').strip()
    mine = str(artifact_exact or '').strip()
    return bool(mine) and theirs == mine


def other_skill_in_the_way(scope: str, name: str, project_path: str | None,
                           project_id: str | None,
                           artifact_exact: str) -> dict[str, Any] | None:
    """The installed skill a promote under ``name`` would overwrite, unless it
    is this artifact's own earlier install. ``None`` when the name is free, or
    when the skill there carries the artifact's fingerprint."""
    rec = _installed(scope, name, project_path, project_id)
    if rec is None or _same_pattern(rec, artifact_exact):
        return None
    return _describe(rec, scope, name, project_id)


def _describe(rec: dict[str, Any], scope: str, name: str,
              project_id: str | None) -> dict[str, Any]:
    return {
        'name': name,
        'scope': scope,
        'project_id': project_id if scope == 'project' else None,
        'description': rec.get('description') or '',
    }


def conflict_payload(existing: dict[str, Any]) -> dict[str, Any]:
    """The 409 body. ``existing`` is what the confirm in the UI names."""
    where = 'global' if existing.get('scope') == 'global' else 'project'
    return {
        'ok': False,
        'conflict': CONFLICT,
        'existing': existing,
        'error': (f'A {where} skill named "{existing.get("name")}" already '
                  'exists and did not come from this proposal. Nothing was '
                  'installed. Confirm to replace it.'),
    }


def decide(*, scope: str, name: str, project_path: str | None,
           project_id: str | None, artifact_exact: str,
           request_body: dict[str, Any],
           name_is_fresh_from_a_model: bool) -> tuple[bool, dict[str, Any] | None]:
    """``(overwrite, conflict)`` for one promote.

    ``conflict`` is the 409 body, or ``None`` to go ahead with ``overwrite``.

    The person's yes is ``replace_existing`` being exactly JSON ``true``. When
    the request also carries ``replace_name`` (the UI sends back the name its
    confirm showed), the yes holds only for that name. A reframe asks the
    model for the name on every call, so the retry can land on a different
    skill than the one the person was shown: there the name is required.
    """
    rec = _installed(scope, name, project_path, project_id)
    if rec is None:
        # Free name, or a SKILL.md that could not be read. overwrite=False: if
        # anything is there by the time of the write, write_skill raises
        # FileExistsError and the route answers that as a conflict too.
        return False, None
    if _same_pattern(rec, artifact_exact):
        return True, None
    agreed = request_body.get('replace_existing') is True
    named = request_body.get('replace_name')
    if agreed and (named is not None or name_is_fresh_from_a_model):
        agreed = isinstance(named, str) and named == name
    if not agreed:
        return False, conflict_payload(_describe(rec, scope, name, project_id))
    return True, None
