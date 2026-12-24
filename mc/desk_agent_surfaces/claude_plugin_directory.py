"""Claude plugin directory (MC-1151 P3, DARK). Data only.

A skill is not a submission type of its own: it goes inside a plugin folder
with `.claude-plugin/plugin.json`. The directory also takes MCP connectors, a
different submission that this checklist does not cover.
"""
from mc.desk_agent_surfaces.base import (
    Limit, Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

_READ = '2026-12-24'

TEMPLATE = SurfaceTemplate(
    'plugin_listing', 'claude_plugin_directory', 'markdown',
    (TemplateField('name', 'name'),
     TemplateField('description', 'claim'),
     TemplateField('repository_url', 'url'),
     TemplateField('capability', 'claim'),
     TemplateField('limitations', 'claim')),
    '# Claude plugin directory worksheet\n\n'
    '- Name: {name}\n'
    '- Description: {description}\n'
    '- Repository: {repository_url}\n\n'
    '## What it does\n\n'
    '{capability}\n\n'
    '## Limitations\n\n'
    '{limitations}\n',
    limits=(Limit('name', 64, r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?'),),
)

SURFACE = Surface(
    surface_id='claude_plugin_directory',
    title='Claude plugin directory',
    kinds=('plugin', 'skill'),
    requirements=(
        Requirement('github_repo', 'GitHub repository URL',
                    'The directory reads plugins from a GitHub repository.', check='github_repo'),
        Requirement('plugin_manifest', 'a plugin folder with .claude-plugin/plugin.json',
                    'A skill must be inside a plugin folder. The Desk does not build one.'),
        Requirement('license', 'a license',
                    'A LICENSE file in the plugin folder, or a license in plugin.json.'),
        Requirement('readme', 'a README of at least 40 words',
                    'The README sits in the plugin folder.'),
        Requirement('paid_plan', 'a paid Claude plan with permission to submit',
                    'Free accounts cannot submit. On Team and Enterprise an Owner submits; on '
                    'Enterprise an Owner can also grant the Directory permission.'),
    ),
    template=TEMPLATE,
    prefill=(('name', 'identity'), ('repository_url', 'public_url')),
    sources=(
        Source('https://claude.com/docs/plugins/submit', _READ),
        Source('https://claude.com/docs/plugins/pre-submission-checklist', _READ),
        Source('https://claude.com/docs/directory/publish', _READ),
    ),
    steps=(
        'Put the name and description from the worksheet in plugin.json, and the rest in the '
        'README.',
        'Open https://claude.ai/directory/manage, choose Submit new, then Plugin bundle.',
        'Enter the repository, then choose Validate and fix any blocking finding.',
        'Check the listing details, then answer the data handling and compliance questions.',
        'Choose Submit for review.',
        'After it passes, choose Publish. The repository must be public before the listing '
        'goes live.',
    ),
    not_applicable='The Claude plugin directory takes a plugin folder.',
    kind_notes=(('mcp_server', 'This directory takes a plugin folder here. An MCP server on its '
                 'own is submitted as a connector, which this checklist does not cover.'),),
)
