"""Markdown for agents documentation card (MC-1151 P3, DARK). Data only.

A checklist for format negotiation: the same page, sent as Markdown when the
request asks for it. The text states checks to make, not what a site does.
"""
from mc.desk_agent_surfaces.base import (
    Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

TEMPLATE = SurfaceTemplate(
    'markdown_check', 'markdown_for_agents', 'markdown',
    (TemplateField('name', 'name'),
     TemplateField('page_url', 'url')),
    '# Markdown page check for {name}\n\n'
    '- Page to check: {page_url}\n'
    '- Check that a request with the header `Accept: text/markdown` returns the page as '
    'Markdown.\n'
    '- Check that the response has the header `content-type: text/markdown`.\n'
    '- Check that the response has the header `vary: accept`.\n'
    '- Check that the Markdown and the HTML say the same things.\n'
    '- Check that no separate copy is written for one kind of reader.\n',
)

SURFACE = Surface(
    surface_id='markdown_for_agents',
    title='Markdown for agents',
    kinds=(),
    requirements=(
        Requirement('public_docs', 'a public documentation page',
                    'A page about this product that people can read without signing in.'),
        Requirement('site_responses', 'control of how that site answers requests',
                    'You, or your host, can return Markdown when a request asks for it.'),
    ),
    template=TEMPLATE,
    prefill=(('name', 'name'), ('page_url', 'public_url')),
    sources=(Source('https://developers.cloudflare.com/fundamentals/reference/'
                    'markdown-for-agents/', '2026-12-24'),),
    steps=(
        'Turn on Markdown responses in your site or host. On Cloudflare this is Markdown for '
        'Agents, on Pro plans and above.',
        'Work through the checklist on one documentation page.',
    ),
    product_level=True,
)
