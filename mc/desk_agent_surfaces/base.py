"""Shapes shared by the agent-listing surfaces (MC-1151 P3, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 3. A surface is data: which
artifact kinds it takes, what must be true before it applies, the text template
and the dated official submission steps. `applicability` judges it.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from mc import desk_agent_schema as S
from mc.desk_agent_template import Template

# Derived from the artifact record itself; any other requirement is confirmed
# by the owner.
CHECKS = ('', 'github_repo', 'registry_name', 'skill_name')
# Where a prefilled field can come from.
PREFILL_SOURCES = ('name', 'identity', 'public_url', 'version', 'github_slug')


@dataclass(frozen=True)
class Source:
    """An official instructions page and the day it was read."""
    url: str
    read_on: str


@dataclass(frozen=True)
class Requirement:
    key: str
    label: str                     # short; used in the one-line reason
    detail: str
    kinds: tuple[str, ...] = ()    # () means every kind the surface takes
    check: str = ''                # '' means the owner confirms it


@dataclass(frozen=True)
class Limit:
    """A field rule the surface publishes."""
    field: str
    max_chars: int
    pattern: str = ''


@dataclass(frozen=True)
class SurfaceTemplate(Template):
    """A `Template` that will not render a field the surface would reject.

    Refused whole, never cut short. `render` is what prepare and export both
    call, so an over-limit value is neither saved nor released.
    """
    limits: tuple[Limit, ...] = ()

    def problems(self, fields: dict[str, str]) -> list[str]:
        out = []
        for limit in self.limits:
            value = fields.get(limit.field, '')
            if len(value) > limit.max_chars:
                out.append(f'fields.{limit.field}: this surface allows at most '
                           f'{limit.max_chars} characters')
            elif value and limit.pattern and not re.fullmatch(limit.pattern, value):
                out.append(f'fields.{limit.field}: not in the form this surface accepts')
        return out

    def render(self, fields: dict[str, str]) -> str:
        problems = self.problems(fields)
        if problems:
            raise S.SchemaError('; '.join(problems))
        return super().render(fields)


@dataclass(frozen=True)
class Surface:
    surface_id: str
    title: str
    kinds: tuple[str, ...]                    # artifact kinds it can take
    requirements: tuple[Requirement, ...]
    template: SurfaceTemplate
    prefill: tuple[tuple[str, str], ...]      # (field, prefill source)
    sources: tuple[Source, ...]
    steps: tuple[str, ...]                    # what the user does, in order
    not_applicable: str = ''                  # why other kinds are refused
    kind_notes: tuple[tuple[str, str], ...] = ()   # (kind, more exact reason)
    product_level: bool = False               # needs no artifact

    def __post_init__(self) -> None:
        S.require_choice('surface_id', self.surface_id, S.SURFACE_IDS)
        if self.template.surface_id != self.surface_id:
            raise S.SchemaError('surface: template belongs to another surface')
        for kind in self.kinds:
            S.require_choice('surface.kinds', kind, S.ARTIFACT_KINDS)
        for req in self.requirements:
            S.require_choice('requirement.check', req.check, CHECKS)
        names = {f.name for f in self.template.fields}
        for field, source in self.prefill:
            if field not in names:
                raise S.SchemaError('surface.prefill: unknown field')
            S.require_choice('surface.prefill', source, PREFILL_SOURCES)
        if any(limit.field not in names for limit in self.template.limits):
            raise S.SchemaError('surface.limits: unknown field')
