"""MCP Registry (MC-1151 P3, DARK). Data only.

The registry is in preview and states that breaking changes may occur. Its
100-character description limit is quoted from the quickstart. The text is a
worksheet to copy from, not a `server.json`.
"""
from mc.desk_agent_surfaces.base import (
    Limit, Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

_READ = '2026-12-24'

TEMPLATE = SurfaceTemplate(
    'mcp_listing', 'mcp_registry', 'markdown',
    (TemplateField('server_name', 'name'),
     TemplateField('title', 'name'),
     TemplateField('description', 'claim'),
     TemplateField('repository_url', 'url'),
     TemplateField('documentation_url', 'url', required=False),
     TemplateField('version', 'version', required=False)),
    '# MCP Registry worksheet\n\n'
    '- Server name: {server_name}\n'
    '- Title: {title}\n'
    '- Description: {description}\n'
    '- Repository: {repository_url}\n'
    '- Documentation: {documentation_url}\n'
    '- Version: {version}\n',
    limits=(Limit('description', 100),),
)

SURFACE = Surface(
    surface_id='mcp_registry',
    title='MCP Registry',
    kinds=('mcp_server',),
    requirements=(
        Requirement('server_name', 'server name in namespace/name form',
                    'Record the exact server name, such as io.github.yourname/server.',
                    check='registry_name'),
        Requirement('published', 'published package or public remote URL',
                    'The registry holds only metadata. The package must already be published, '
                    'or the server must have a public remote URL.'),
        Requirement('namespace_owner', 'proof that you own the namespace',
                    'A GitHub account for io.github names, or a DNS record or web file for a '
                    'domain name.'),
    ),
    template=TEMPLATE,
    prefill=(('server_name', 'identity'), ('title', 'name'),
             ('repository_url', 'public_url'), ('version', 'version')),
    sources=(
        Source('https://modelcontextprotocol.io/registry/quickstart', _READ),
        Source('https://modelcontextprotocol.io/registry/authentication', _READ),
        Source('https://modelcontextprotocol.io/registry/package-types', _READ),
    ),
    steps=(
        'Publish the package to its package registry, with the ownership line the registry '
        'asks for (mcpName for npm, mcp-name in the README for PyPI). A remote-only server '
        'skips this.',
        'Install mcp-publisher.',
        'Run mcp-publisher init, then edit server.json using the worksheet.',
        'Run mcp-publisher login with GitHub, DNS or HTTP.',
        'Run mcp-publisher publish.',
    ),
    not_applicable='The MCP Registry lists MCP servers only.',
)
