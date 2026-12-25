"""MC-1151 security review, finding 3: the owner can remove something they ship
(spec docs/desk_v1/AGENT_CHANNEL_SPEC.md section 7).

Its listings keep their drafts and reports, read as not applicable, are not
counted, and cannot be drafted, rechecked or copied. An outcome on a draft that
passed earlier can still be reported.
"""
from __future__ import annotations

import pytest

from mc import desk_agent_projection as P
from mc.desk_agent_export import ExportBlocked, export_revision
from mc.desk_agent_prepare import evaluate
from mc.desk_agent_surfaces import registry as R
from tests.desk_agent_routes_world import ATTACK, MCP_FIELDS, PASSCODE, SERVER, SKILL, World


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def remove(world, *keep):
    """The owner saves the list of what they ship without the other items."""
    return world.ok('PUT', '/artifacts', {'checklist_revision': world.rev(),
                                          'artifacts': list(keep)})


@pytest.fixture
def removed(world):
    """A passing, started MCP Registry listing whose item was then removed."""
    aid, eid, draft = world.ready_mcp()
    remove(world)
    return world, aid, eid, draft


def test_the_item_leaves_the_list_and_its_listing_keeps_the_draft(removed):
    world, aid, eid, draft = removed
    view = world.read()
    assert view['artifacts'] == [] and view['artifacts_declared'] is True
    item = world.item('mcp_registry', aid)
    assert item['entry_id'] == eid
    assert item['status'] == 'not_applicable'
    assert item['reason'] == 'You removed this item from what you ship.'
    assert item['preparation'] is None
    assert item['draft']['rendered_text'] == draft['rendered_text']
    assert [d['id'] for d in item['passed_drafts']] == [draft['id']]
    assert view['readiness'] == {'applicable': 0, 'ready_to_copy': 0}


def test_the_stored_record_loads_and_projects_without_the_item(removed):
    world, _aid, eid, _draft = removed
    doc = world.document()
    assert doc['entries'][eid]['applicability'] == 'not_applicable'
    out = P.project_manual_channel(doc)
    assert [(e['entry_id'], e['preparation']) for e in out['entries']] == [(eid, None)]
    assert out['readiness'] == {'applicable': 0, 'ready_to_copy': 0}


def test_only_the_removed_items_listings_change(world):
    mcp, skill = world.open(SERVER, SKILL)
    world.confirm('mcp_registry', mcp)
    assert world.draft('mcp_registry', mcp, MCP_FIELDS)['result'] == 'pass'
    world.confirm('skills_sh', skill)
    world.entry('skills_sh', skill)
    remove(world, dict(SKILL, id=skill))
    assert world.item('mcp_registry', mcp)['status'] == 'not_applicable'
    assert world.item('skills_sh', skill)['status'] == 'applicable'


def test_the_old_draft_cannot_be_copied(removed):
    world, _aid, _eid, draft = removed
    r = world.export(draft['id'], draft['content_hash'])
    assert r.status_code == 409
    assert r.json['reason'] == 'entry_not_applicable'
    assert r.json['message'] == ('This cannot be copied. '
                                 'You removed this item from what you ship.')
    assert draft['rendered_text'] not in r.get_data(as_text=True)


def test_no_new_draft_and_no_new_check(removed):
    world, _aid, eid, draft = removed
    before = world.record().read_bytes()
    for path, body in (
            ('/drafts', {'entry_id': eid, 'fields': draft['fields'],
                         'field_evidence': draft['field_evidence']}),
            (f"/drafts/{draft['id']}/recheck", {})):
        for headers in ({}, {'Origin': 'http://localhost:5199'}):
            r = world.call('POST', path, {'checklist_revision': world.rev(), **body},
                           headers=headers)
            assert r.status_code == 409, (path, r.get_data(as_text=True))
            assert r.json['message'] == 'You removed this item from what you ship.'
    assert world.record().read_bytes() == before


def test_the_removed_item_cannot_be_opened_or_answered(removed):
    world, aid, _eid, _draft = removed
    r = world.call('POST', '/entries', {'surface_id': 'mcp_registry', 'artifact_id': aid})
    assert r.status_code == 404
    r = world.call('PUT', '/requirements', {
        'checklist_revision': world.rev(), 'surface_id': 'mcp_registry', 'artifact_id': aid,
        'answers': {'published': True}})
    assert r.status_code == 404


def test_an_outcome_on_the_draft_that_passed_can_still_be_reported(removed):
    world, aid, eid, draft = removed
    world.ok('POST', '/outcomes', {
        'checklist_revision': world.rev(), 'entry_id': eid, 'revision_id': draft['id'],
        'content_hash': draft['content_hash'], 'outcome': 'listed', 'passcode': PASSCODE})
    item = world.item('mcp_registry', aid)
    assert item['outcome'] == 'listed'
    assert len(item['outcome_history']) == 1


def test_a_held_draft_stays_readable_after_removal(world):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    out = world.draft('mcp_registry', aid, dict(MCP_FIELDS, description=ATTACK))
    assert out['result'] == 'refuse'
    remove(world)
    item = world.item('mcp_registry', aid)
    assert item['preparation'] is None and ATTACK in item['draft']['rendered_text']
    assert item['passed_drafts'] == []


def test_the_shared_check_holds_a_removed_item_even_if_stored_state_is_stale(world):
    """`evaluate` judges prepare, recheck and export; it does not lean on the
    stored applicability."""
    aid, eid, draft = world.ready_mcp()
    store = world.document()
    store['checklist']['artifacts'] = []
    assert store['entries'][eid]['applicability'] == 'applicable'
    assert evaluate(store, store['revisions'][draft['id']], R.TEMPLATES).result == 'unreviewed'


def test_the_store_itself_lets_no_removed_item_out(world):
    """The export gate alone, without the route's second assessment."""
    from mc.blueprints import desk_agent_routes
    _aid, _eid, draft = world.ready_mcp()
    remove(world)
    with pytest.raises(ExportBlocked):
        export_revision(desk_agent_routes._s(), R.TEMPLATES, 'proj1', world.cid, draft['id'],
                        draft['content_hash'])


def test_a_copy_of_the_checklist_leaves_the_removed_items_behind(removed):
    from mc import desk
    from mc.blueprints import desk_agent_routes
    world, _aid, _eid, _draft = removed
    third = desk.create_campaign('Third', 'A copy', project_id='proj1', voiceless_ok=True)['id']
    copy = desk_agent_routes._s().copy_checklist('proj1', world.cid, third)
    assert copy['entries'] == {} and copy['revisions'] == {}
