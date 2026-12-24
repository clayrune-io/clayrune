"""llms.txt documentation card (MC-1151 P3, DARK). Data only.

A proposal (llmstxt.org, v2.1), not a standard: an H1 name, a short quoted
summary and Markdown link lists.
"""
from mc.desk_agent_surfaces.base import (
    Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

TEMPLATE = SurfaceTemplate(
    'llms_index', 'llms_txt', 'markdown',
    (TemplateField('name', 'name'),
     TemplateField('summary', 'claim'),
     TemplateField('documentation_url', 'url')),
    '# {name}\n\n'
    '> {summary}\n\n'
    '## Docs\n\n'
    '- [Documentation]({documentation_url})\n',
)

SURFACE = Surface(
    surface_id='llms_txt',
    title='llms.txt',
    kinds=(),
    requirements=(
        Requirement('public_docs', 'a public documentation page',
                    'A page about this product that people can read without signing in.'),
        Requirement('site_files', 'a site you can add a file to',
                    'You can place a file on that site.'),
    ),
    template=TEMPLATE,
    prefill=(('name', 'name'), ('documentation_url', 'public_url')),
    sources=(Source('https://llmstxt.org/', '2026-12-24'),),
    steps=(
        'Save the text as llms.txt.',
        'Put it at the root of your site, or in the folder whose pages it describes.',
    ),
    product_level=True,
)
