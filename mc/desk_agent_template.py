"""Declarative output templates for agent listings (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 5 and 9. A template is
DATA: typed fields plus the fixed text around them. No template body ships in
P2; P3's surface modules declare them.

`version` carries a hash of the whole template, so changing one character of
its fixed text or field list makes every revision and lint pass made with the
old one stale.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from mc import desk_agent_lint as L
from mc import desk_agent_schema as S

_NAME = re.compile(r'[a-z][a-z0-9_]{0,40}')
_SLOT = re.compile(r'\{([a-z][a-z0-9_]{0,63})\}')


@dataclass(frozen=True)
class TemplateField:
    name: str
    kind: str               # one of desk_agent_lint.FIELD_KINDS
    required: bool = True


@dataclass(frozen=True)
class Template:
    name: str
    surface_id: str
    fmt: str                # one of desk_agent_lint.FORMATS
    fields: tuple[TemplateField, ...]
    body: Any               # str with {slots}; for json, a JSON-able structure

    def __post_init__(self) -> None:
        S.require_choice('surface_id', self.surface_id, S.SURFACE_IDS)
        S.require_choice('template.fmt', self.fmt, L.FORMATS)
        if not _NAME.fullmatch(self.name):
            raise S.SchemaError('template.name: invalid')
        names = [f.name for f in self.fields]
        if not names or len(names) != len(set(names)):
            raise S.SchemaError('template.fields: empty or duplicated')
        for f in self.fields:
            S.require_choice('template.field.kind', f.kind, L.FIELD_KINDS)
            if f.name == L.RENDERED or f.name.startswith('evidence_'):
                raise S.SchemaError('template.field.name: reserved')
        slots = set(_SLOT.findall(json.dumps(self.body)))
        if slots != set(names):
            raise S.SchemaError('template.body: slots must match the fields exactly')
        if (self.fmt == 'json') == isinstance(self.body, str):
            raise S.SchemaError('template.body: structure for json, text otherwise')

    @property
    def version(self) -> str:
        digest = S.canonical_hash([self.surface_id, self.fmt, self.body,
                                   [[f.name, f.kind, f.required] for f in self.fields]])
        return f'{self.name}+{digest[7:23]}'

    def render(self, fields: dict[str, str]) -> str:
        """The exact output text. Single pass: braces inside a value are not
        re-expanded."""
        if set(fields) != {f.name for f in self.fields}:
            raise S.SchemaError('fields: must be exactly the template fields')

        def fill(node: Any) -> Any:
            if isinstance(node, str):
                return _SLOT.sub(lambda m: fields[m.group(1)], node)
            if isinstance(node, dict):
                return {k: fill(v) for k, v in node.items()}
            if isinstance(node, (list, tuple)):
                return [fill(v) for v in node]
            return node

        if self.fmt == 'json':
            return json.dumps(fill(self.body), indent=2, ensure_ascii=False) + '\n'
        return fill(self.body)
