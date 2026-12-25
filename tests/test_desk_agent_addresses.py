"""MC-1151 security review, finding 1: an address passes only if a person
recorded it (spec docs/desk_v1/AGENT_CHANNEL_SPEC.md section 6).

Recorded means: the public page of an artifact in the checklist (a listing
about one artifact: that one's), or the page of an owner_provided evidence
record cited for the same field.
"""
from __future__ import annotations

import pytest

from mc.desk_agent_export import ExportBlocked
from mc.desk_agent_prepare import prepare
from mc.desk_agent_surfaces import registry as R
from tests import test_desk_agent_surfaces as SF
from tests.desk_agent_routes_world import DOCS, MCP_FIELDS, REPO, SERVER, World

EVIL = 'https://github.com/mallory-example/atlas'
OTHER = dict(SERVER, name='Atlas Mirror', public_url='https://github.com/atlas-example/mirror',
             identity='io.github.atlas/mirror')

URL_FIELDS = [(sid, f.name) for sid, s in R.SURFACES.items()
              for f in s.template.fields if f.kind == 'url']


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def agent_draft(world, entry_id, fields, evidence):
    """What the review did: a plain curl, no Origin, the owner's evidence ids."""
    r = world.call('POST', '/drafts', {
        'checklist_revision': world.rev(), 'entry_id': entry_id, 'fields': fields,
        'field_evidence': evidence}, headers={})
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.json


def held(out, field):
    assert out['result'] == 'unreviewed', out
    assert {'A04'} == {f['rule_id'] for f in out['findings'] if f['field'] == field}, out


def test_an_agent_cannot_swap_in_another_repository(world):
    aid, eid, owners = world.ready_mcp()
    out = agent_draft(world, eid, dict(owners['fields'], repository_url=EVIL),
                      owners['field_evidence'])
    held(out, 'repository_url')
    item = world.item('mcp_registry', aid)
    assert item['preparation'] == 'unreviewed'
    r = world.export(item['draft']['id'], item['draft']['content_hash'])
    assert r.status_code == 409
    assert EVIL not in r.get_data(as_text=True)


def test_an_agent_can_reuse_the_addresses_a_person_gave(world):
    aid, eid, owners = world.ready_mcp()
    out = agent_draft(world, eid, owners['fields'], owners['field_evidence'])
    assert out['result'] == 'pass', out['findings']
    assert world.item('mcp_registry', aid)['preparation'] == 'ready_to_copy'


@pytest.mark.parametrize('sid,field', URL_FIELDS, ids=[f'{s}-{f}' for s, f in URL_FIELDS])
def test_every_address_field_of_every_surface_is_held(tmp_path, sid, field):
    w = SF.World(tmp_path, sid)
    rev, result = w.prepare(SF.FACTS[sid])
    assert result['result'] == 'pass', result['findings']
    cited = rev['field_evidence']
    _doc, rev, result = prepare(w.store, R.TEMPLATES, 'proj1', 'camp-a', w.rev(), w.entry,
                                fields={**SF.FACTS[sid], field: EVIL}, field_evidence=cited)
    assert result['result'] == 'unreviewed', result
    assert ('A04', field) in {(f['rule_id'], f['field']) for f in result['findings']}
    with pytest.raises(ExportBlocked):
        w.export(rev)


@pytest.mark.parametrize('variant', [REPO + '/', REPO.upper().replace('HTTPS', 'https'),
                                     REPO + '?tab=readme', REPO + '#install'])
def test_the_match_is_exact(world, variant):
    _aid, eid, owners = world.ready_mcp()
    held(agent_draft(world, eid, dict(owners['fields'], repository_url=variant),
                     owners['field_evidence']), 'repository_url')


def test_an_artifact_listing_takes_only_its_own_artifacts_page(world):
    aid, _other = world.open(SERVER, OTHER)
    world.confirm('mcp_registry', aid)
    out = world.draft('mcp_registry', aid, MCP_FIELDS)
    assert out['result'] == 'pass', out['findings']
    owners = world.item('mcp_registry', aid)
    cited = {k: v for k, v in owners['draft']['field_evidence'].items() if k != 'repository_url'}
    held(agent_draft(world, owners['entry_id'],
                     dict(owners['draft']['fields'], repository_url=OTHER['public_url']), cited),
         'repository_url')


def test_evidence_recorded_for_another_field_does_not_count(world):
    _aid, eid, owners = world.ready_mcp()
    # The owner's evidence for documentation_url, cited for repository_url.
    cited = dict(owners['field_evidence'],
                 repository_url=owners['field_evidence']['documentation_url'])
    held(agent_draft(world, eid, dict(owners['fields'], repository_url=DOCS), cited),
         'repository_url')


def test_changing_the_artifacts_page_stops_the_old_draft_from_copying(world):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    cited = world.cite('mcp_registry', aid, MCP_FIELDS)
    del cited['repository_url']          # recorded by the artifact's page alone
    out = world.draft('mcp_registry', aid, MCP_FIELDS, evidence=cited)
    assert out['result'] == 'pass', out['findings']
    item = world.item('mcp_registry', aid)
    draft = item['draft']
    assert draft['address_changed'] is False
    assert world.export(draft['id'], draft['content_hash']).status_code == 200

    moved = dict(SERVER, id=aid, public_url='https://github.com/atlas-example/atlas-2')
    world.ok('PUT', '/artifacts', {'checklist_revision': world.rev(), 'artifacts': [moved]})
    item = world.item('mcp_registry', aid)
    assert item['preparation'] == 'unreviewed'
    assert item['draft']['address_changed'] is True
    assert item['addresses']['repository_url'] == {'value': REPO, 'recorded': False}
    assert world.export(draft['id'], draft['content_hash']).status_code == 409
    r = world.ok('POST', f"/drafts/{draft['id']}/recheck",
                 {'checklist_revision': world.rev()})
    assert r['result'] == 'unreviewed'
    assert world.export(draft['id'], draft['content_hash']).status_code == 409


def test_the_screen_is_told_which_addresses_are_recorded(world):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    # Before a draft: what the form would be prefilled with.
    assert world.item('mcp_registry', aid)['addresses'] == {
        'repository_url': {'value': REPO, 'recorded': True}}
    cited = world.cite('mcp_registry', aid, MCP_FIELDS)
    del cited['documentation_url']
    held(world.draft('mcp_registry', aid, MCP_FIELDS, evidence=cited), 'documentation_url')
    item = world.item('mcp_registry', aid)
    assert item['addresses']['documentation_url'] == {'value': DOCS, 'recorded': False}

    # "This is my address": the person records it, then it is cited for the field.
    cited['documentation_url'] = [world.evidence(DOCS, 'documentation_url', source_url=DOCS)]
    out = world.draft('mcp_registry', aid, MCP_FIELDS, evidence=cited,
                      entry_id=item['entry_id'])
    assert out['result'] == 'pass', out['findings']
    assert world.item('mcp_registry', aid)['addresses']['documentation_url'] == {
        'value': DOCS, 'recorded': True}
