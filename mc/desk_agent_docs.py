"""The documentation cards every product sees (MC-1151 P3, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 3. Three cards. The
Context7 card points at the Context7 listing surface: it has no template,
entry or assessment of its own, so there is one copy of each.

Data only.
"""
from __future__ import annotations

from dataclasses import dataclass

# The spec's exact words. Do not reword.
EVIDENCE_LABEL = 'no measured effect on recommendations'
LISTINGS_NOTE = ('Being submitted or listed is an operational result. This feature has '
                 'established no measured effect on recommendations.')


@dataclass(frozen=True)
class DocsCard:
    card_id: str
    title: str
    surface_id: str        # whose template and assessment the card shows
    summary: str
    label: str = EVIDENCE_LABEL


CARDS = (
    DocsCard('llms_txt', 'llms.txt', 'llms_txt',
             'A short index of the product and its public documentation.'),
    DocsCard('markdown_for_agents', 'Markdown for agents', 'markdown_for_agents',
             'The same documentation page, sent as Markdown when a request asks for it.'),
    DocsCard('context7', 'Context7', 'context7',
             'The Context7 entry from the listings above.'),
)
