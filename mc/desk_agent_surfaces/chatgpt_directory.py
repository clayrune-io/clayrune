"""ChatGPT plugin directory (MC-1151 P3, DARK). Data only.

OpenAI's pages now say "plugins", not "apps". A submission is a plugin ZIP with
MCP connections, skills or both. The Desk does not build the ZIP, so a product
without one stays blocked. Field limits are quoted from the submission page.
"""
from mc.desk_agent_surfaces.base import (
    Limit, Requirement, Source, Surface, SurfaceTemplate,
)
from mc.desk_agent_template import TemplateField

_READ = '2026-12-24'
_SERVER = ('mcp_server', 'app_integration')
_BUNDLE = ('plugin', 'skill')

TEMPLATE = SurfaceTemplate(
    'chatgpt_listing', 'chatgpt_directory', 'markdown',
    (TemplateField('package_name', 'name'),
     TemplateField('display_name', 'name'),
     TemplateField('short_description', 'claim'),
     TemplateField('long_description', 'claim'),
     TemplateField('developer_name', 'name'),
     TemplateField('website_url', 'url', required=False),
     TemplateField('support_url', 'url', required=False),
     TemplateField('privacy_url', 'url', required=False),
     TemplateField('terms_url', 'url', required=False)),
    '# ChatGPT plugin directory worksheet\n\n'
    '- name: {package_name}\n'
    '- displayName: {display_name}\n'
    '- shortDescription: {short_description}\n'
    '- developerName: {developer_name}\n'
    '- websiteURL: {website_url}\n'
    '- supportURL: {support_url}\n'
    '- privacyPolicyURL: {privacy_url}\n'
    '- termsOfServiceURL: {terms_url}\n\n'
    '## longDescription\n\n'
    '{long_description}\n',
    limits=(
        Limit('package_name', 64, r'[a-z0-9]+(?:-[a-z0-9]+)*'),
        Limit('display_name', 30),
        Limit('short_description', 30),
        Limit('long_description', 4000),
        Limit('developer_name', 80),
        Limit('website_url', 1024),
        Limit('support_url', 1024),
        Limit('privacy_url', 1024),
        Limit('terms_url', 1024),
    ),
)

SURFACE = Surface(
    surface_id='chatgpt_directory',
    title='ChatGPT plugin directory',
    kinds=('app_integration', 'mcp_server', 'plugin', 'skill'),
    requirements=(
        Requirement('plugin_zip', 'a plugin ZIP you have already built',
                    'The ZIP holds MCP connections, skills or both. The Desk does not build it.'),
        Requirement('verified_identity', 'a verified OpenAI developer identity',
                    'Individual or business verification in OpenAI organization settings.'),
        Requirement('submit_permission', 'permission to submit',
                    'An organization Owner, or a member with Apps Management Write.'),
        Requirement('remote_server', 'a public HTTPS MCP server',
                    'A stable public address, without API keys, fixed bearer tokens or server '
                    'headers. A local server goes through a separate desktop-only route.',
                    kinds=_SERVER),
        Requirement('domain_token', 'control of the server domain',
                    'You serve a token at /.well-known/openai-apps-challenge.', kinds=_SERVER),
        Requirement('review_links', 'website, support, privacy and terms pages',
                    'All four are required for review of an MCP plugin.', kinds=_SERVER),
        Requirement('review_tests', 'review test cases and a demo recording',
                    'Five positive and three negative test cases, a recording and release '
                    'notes.', kinds=_SERVER),
        Requirement('bundle_server', 'any MCP server in the ZIP meets the server rules',
                    'Confirm if the plugin holds skills only, or if its server is public HTTPS '
                    'with a verified domain and complete review material.', kinds=_BUNDLE),
    ),
    template=TEMPLATE,
    prefill=(('display_name', 'name'),),
    sources=(
        Source('https://developers.openai.com/apps-sdk/deploy/submission', _READ),
        Source('https://developers.openai.com/apps-sdk/app-submission-guidelines', _READ),
    ),
    steps=(
        'Put the worksheet values in the plugin manifest and rebuild the ZIP.',
        'Choose the organization, project and verified developer identity.',
        'Open https://platform.openai.com/plugins and choose Upload new or existing plugin.',
        'Upload the ZIP and fix any issue under Metadata & Skills.',
        'For an MCP server, open MCPs, connect it, verify the domain and fix scan findings.',
        'Fill in the review details, choose Submit for review and accept the policy '
        'statements.',
        'After approval, choose Publish plugin.',
    ),
    not_applicable='The ChatGPT directory takes plugins with MCP connections or skills.',
)
