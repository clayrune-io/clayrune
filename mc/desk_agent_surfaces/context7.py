"""Context7 (MC-1151 P3, DARK). Data only.

The add page takes a public GitHub repository. `context7.json` also accepts a
`rules` list of guidance for coding agents: it is never generated here, and no
text written there would be exempt from the lint.
"""
from mc.desk_agent_surfaces.base import (
    Limit, Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

_READ = '2026-12-24'

TEMPLATE = SurfaceTemplate(
    'context7_listing', 'context7', 'markdown',
    (TemplateField('repository_url', 'url'),
     TemplateField('title', 'name'),
     TemplateField('summary', 'claim'),
     TemplateField('version', 'version', required=False)),
    '# Context7 worksheet\n\n'
    '- Repository to paste: {repository_url}\n'
    '- projectTitle: {title}\n'
    '- description: {summary}\n'
    '- Version: {version}\n',
    limits=(Limit('title', 100), Limit('summary', 500)),
)

SURFACE = Surface(
    surface_id='context7',
    title='Context7',
    kinds=('library', 'mcp_server', 'plugin', 'skill', 'app_integration'),
    requirements=(
        Requirement('github_repo', 'GitHub repository URL',
                    'The add page takes a public GitHub repository.', check='github_repo'),
        Requirement('developer_docs', 'public developer documentation',
                    'The repository is public and holds documentation for developers.'),
    ),
    template=TEMPLATE,
    prefill=(('repository_url', 'public_url'), ('title', 'name'), ('version', 'version')),
    sources=(
        Source('https://context7.com/docs/adding-libraries', _READ),
        Source('https://context7.com/docs/library-owners', _READ),
    ),
    steps=(
        'Open https://context7.com/add-library and select the GitHub tab.',
        'Paste the repository address.',
        'Optional: add context7.json to the repository with projectTitle and description from '
        'the worksheet.',
        'Submit.',
    ),
    not_applicable='Context7 indexes developer documentation for a library or tool.',
)
