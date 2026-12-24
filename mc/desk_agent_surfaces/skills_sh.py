"""skills.sh (MC-1151 P3, DARK). Data only.

There is no submission step: the FAQ says a skill appears on the leaderboard
from anonymous telemetry when people install it. The text is installation
documentation for the owner's README.
"""
from mc.desk_agent_surfaces.base import (
    Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

_READ = '2026-12-24'

TEMPLATE = SurfaceTemplate(
    'skill_readme', 'skills_sh', 'markdown',
    (TemplateField('skill_name', 'name'),
     TemplateField('summary', 'claim'),
     TemplateField('repository', 'name'),
     TemplateField('repository_url', 'url')),
    '## {skill_name}\n\n'
    '{summary}\n\n'
    # Same paragraph as the command on purpose: on its own the command block
    # has no English word in it and lint rule A06 cannot read it.
    'Run this to add it with the skills tool:\n'
    '```\n'
    'npx skills add {repository} --skill {skill_name}\n'
    '```\n\n'
    '[Source repository]({repository_url})\n',
)

SURFACE = Surface(
    surface_id='skills_sh',
    title='skills.sh',
    kinds=('skill',),
    requirements=(
        Requirement('github_repo', 'GitHub repository URL',
                    'skills.sh lists skills hosted in GitHub repositories.',
                    check='github_repo'),
        Requirement('skill_name', 'skill name in lowercase with hyphens',
                    'The exact name field from SKILL.md.', check='skill_name'),
        Requirement('skill_md', 'a SKILL.md with name and description',
                    'In a public repository, in a folder the skills tool searches, such as '
                    'skills/.'),
        Requirement('readme', 'a README that explains the skill',
                    'The repository has a README saying how to use the skill.'),
    ),
    template=TEMPLATE,
    prefill=(('skill_name', 'identity'), ('repository', 'github_slug'),
             ('repository_url', 'public_url')),
    sources=(
        Source('https://www.skills.sh/docs/faq', _READ),
        Source('https://github.com/vercel-labs/skills', _READ),
        Source('https://github.com/vercel-labs/skills/blob/main/docs/creating-skills.md', _READ),
    ),
    steps=(
        'Add the text to the README of the public skill repository and push it.',
        'There is nothing to submit. The skill appears on skills.sh after people install it '
        'with the skills tool.',
    ),
    not_applicable='skills.sh lists installable skills only.',
    kind_notes=(('plugin', 'skills.sh lists skills. If this plugin ships one, add the skill '
                 'as its own item.'),),
)
