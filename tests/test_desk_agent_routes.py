"""MC-1151 P4a: what the Agent listings screen can read and change."""
from __future__ import annotations

import json
import socket
import subprocess
import urllib.request

import pytest

from mc.desk_agent_docs import EVIDENCE_LABEL, LISTINGS_NOTE
from tests.desk_agent_routes_world import (
    APP, DESC, DOCS, MCP_FIELDS, ORIGIN, PASSCODE, SERVER, SKILL, World,
)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_read_before_open_shows_every_surface_and_writes_nothing(world):
    before = world.snapshot()
    out = world.read()
    assert world.snapshot() == before
    assert out['exists'] is False and out['checklist'] is None
    assert [s['surface_id'] for s in out['surfaces']] == [
        'mcp_registry', 'claude_plugin_directory', 'chatgpt_directory', 'context7',
        'skills_sh', 'llms_txt', 'markdown_for_agents']
    assert out['readiness'] == {'applicable': 0, 'ready_to_copy': 0}
    assert out['listings_note'] == LISTINGS_NOTE
    assert [c['card_id'] for c in out['docs_cards']] == [
        'llms_txt', 'markdown_for_agents', 'context7']
    assert {c['label'] for c in out['docs_cards']} == {EVIDENCE_LABEL}
    for surface in out['surfaces']:
        assert surface['title'] and surface['steps'] and surface['fields']
        assert all(s['url'].startswith('https://') and s['read_on'] for s in surface['sources'])
    registry = out['surfaces'][0]
    limits = {f['name']: f['max_chars'] for f in registry['fields']}
    assert limits['description'] == 100


def test_get_routes_change_nothing_and_make_no_outside_call(world, monkeypatch):
    aid, _eid, draft = world.ready_mcp()

    def no(*a, **k):
        raise AssertionError('a read reached outside the store')

    monkeypatch.setattr(subprocess, 'Popen', no)
    monkeypatch.setattr(subprocess, 'run', no)
    monkeypatch.setattr(urllib.request, 'urlopen', no)
    monkeypatch.setattr(socket.socket, 'connect', no)
    before = world.snapshot()
    for _ in range(2):
        world.read()
        assert world.export(draft['id'], draft['content_hash']).status_code == 200
        assert world.export(draft['id'], 'nope').status_code == 409
        assert world.export('rev_' + '0' * 16, draft['content_hash']).status_code in (400, 404, 409)
    assert world.snapshot() == before


def test_opening_twice_creates_one_checklist_and_one_entry(world):
    aid = world.open(SERVER)[0]
    first = world.read()['checklist']
    assert world.ok('POST', body={})['checklist']['id'] == first['id']
    entry = world.entry('mcp_registry', aid)
    revision = world.rev()
    assert world.entry('mcp_registry', aid) == entry
    assert world.rev() == revision


def test_three_answer_states_stay_distinct_and_drive_status(world):
    aid = world.open(SERVER)[0]
    item = world.item('mcp_registry', aid)
    assert item['status'] == 'needs_information'
    assert {q['key']: q['answer'] for q in item['requirements']} == {
        'server_name': 'confirmed', 'published': 'not_answered',
        'namespace_owner': 'not_answered'}

    world.answer('mcp_registry', aid, {'published': True, 'namespace_owner': False})
    item = world.item('mcp_registry', aid)
    assert {q['key']: q['answer'] for q in item['requirements']} == {
        'server_name': 'confirmed', 'published': 'confirmed', 'namespace_owner': 'missing'}
    assert item['status'] == 'needs_information' and item['reason'].startswith('Missing:')

    world.answer('mcp_registry', aid, {'namespace_owner': None})
    item = world.item('mcp_registry', aid)
    assert item['reason'].startswith('Not confirmed yet:')
    assert world.document()['checklist']['requirement_answers']['mcp_registry'][aid] == {
        'published': True}

    world.answer('mcp_registry', aid, {'namespace_owner': True})
    assert world.item('mcp_registry', aid)['status'] == 'applicable'
    assert world.read()['readiness'] == {'applicable': 0, 'ready_to_copy': 0}
    world.entry('mcp_registry', aid)
    assert world.read()['readiness'] == {'applicable': 1, 'ready_to_copy': 0}


def test_a_client_cannot_send_a_status(world):
    aid = world.open(SERVER)[0]
    eid = world.ok('POST', '/entries', {
        'surface_id': 'mcp_registry', 'artifact_id': aid, 'status': 'applicable',
        'applicability': 'applicable'})['entry_id']
    assert world.document()['entries'][eid]['applicability'] == 'needs_information'
    world.ok('PUT', '/requirements', {
        'checklist_revision': world.rev(), 'surface_id': 'mcp_registry', 'artifact_id': aid,
        'answers': {'published': True}, 'status': 'applicable'})
    assert world.document()['entries'][eid]['applicability'] == 'needs_information'
    for answers in ({'published': 'applicable'}, {'published': 1}, {'status': True},
                    {'server_name': True}, {}, [True]):
        r = world.call('PUT', '/requirements', {
            'checklist_revision': world.rev(), 'surface_id': 'mcp_registry',
            'artifact_id': aid, 'answers': answers})
        assert r.status_code == 400, answers


def test_a_wrong_kind_is_not_applicable_and_left_out_of_counts(world):
    aid = world.open(SKILL)[0]
    registry = world.surface('mcp_registry')['items']
    assert [(i['status'], i['requirements']) for i in registry] == [('not_applicable', [])]
    r = world.call('POST', '/entries', {'surface_id': 'mcp_registry', 'artifact_id': aid})
    assert r.status_code == 409 and r.json['error'] == 'not_applicable'
    r = world.call('PUT', '/requirements', {
        'checklist_revision': world.rev(), 'surface_id': 'mcp_registry', 'artifact_id': aid,
        'answers': {'published': True}})
    assert r.status_code == 409


def test_a_yes_for_one_surface_does_not_confirm_another(world):
    aid = world.open(SKILL)[0]
    world.confirm('claude_plugin_directory', aid)
    readme = [q for q in world.item('skills_sh', aid)['requirements'] if q['key'] == 'readme']
    assert readme[0]['answer'] == 'not_answered'


def test_changed_answer_blocks_the_export_of_a_draft_that_passed(world):
    aid, eid, draft = world.ready_mcp()
    assert world.export(draft['id'], draft['content_hash']).status_code == 200
    assert world.read()['readiness'] == {'applicable': 1, 'ready_to_copy': 1}

    world.answer('mcp_registry', aid, {'published': False})
    r = world.export(draft['id'], draft['content_hash'])
    assert r.status_code == 409 and r.json['reason'] == 'entry_not_applicable'
    assert 'Missing' in r.json['message'] and isinstance(r.json['findings'], list)
    assert world.item('mcp_registry', aid)['preparation'] == 'needs_information'
    # Still counted: only not-applicable entries leave the counts (spec section 6).
    assert world.read()['readiness'] == {'applicable': 1, 'ready_to_copy': 0}

    world.answer('mcp_registry', aid, {'published': True})
    assert world.export(draft['id'], draft['content_hash']).status_code == 200


def test_changed_fact_blocks_the_export_of_a_draft_that_passed(world):
    aid, _eid, draft = world.ready_mcp()
    world.ok('PUT', '/artifacts', {
        'checklist_revision': world.rev(),
        'artifacts': [dict(SERVER, id=aid, identity='not a registry name')]})
    r = world.export(draft['id'], draft['content_hash'])
    assert r.status_code == 409 and r.json['reason'] == 'entry_not_applicable'
    r = world.call('POST', '/drafts', {
        'checklist_revision': world.rev(), 'entry_id': world.item('mcp_registry', aid)['entry_id'],
        'fields': MCP_FIELDS, 'field_evidence': {}})
    assert r.status_code == 201          # needs_information may still be drafted
    assert world.item('mcp_registry', aid)['preparation'] == 'needs_information'


def test_an_artifact_that_stops_fitting_keeps_its_history_but_cannot_export(world):
    aid, eid, draft = world.ready_mcp()
    world.ok('PUT', '/artifacts', {'checklist_revision': world.rev(),
                                   'artifacts': [dict(APP, id=aid)]})
    item = world.item('mcp_registry', aid)
    assert item['status'] == 'not_applicable' and item['entry_id'] == eid
    assert item['draft']['id'] == draft['id'] and item['preparation'] is None
    assert world.export(draft['id'], draft['content_hash']).status_code == 409
    assert world.read()['readiness'] == {'applicable': 0, 'ready_to_copy': 0}
    r = world.call('POST', '/drafts', {
        'checklist_revision': world.rev(), 'entry_id': eid, 'fields': MCP_FIELDS,
        'field_evidence': {}})
    assert r.status_code == 409 and r.json['error'] == 'not_applicable'


def test_export_returns_exactly_the_gate_bytes(world):
    from mc.blueprints import desk_agent_routes
    from mc.desk_agent_export import export_revision
    from mc.desk_agent_surfaces import registry as R
    _aid, _eid, draft = world.ready_mcp()
    r = world.export(draft['id'], draft['content_hash'])
    assert r.status_code == 200
    assert r.data == export_revision(desk_agent_routes._store, R.TEMPLATES, 'proj1', world.cid,
                                     draft['id'], draft['content_hash'])
    assert r.data == draft['rendered_text'].encode('utf-8')
    assert r.mimetype == 'text/plain'
    assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_every_export_refusal_gives_a_reason_and_findings(world):
    aid, eid, draft = world.ready_mcp()
    for bad in (None, '', '0' * 64):
        r = world.export(draft['id'], bad)
        assert r.status_code == 409 and r.json['reason'] == 'hash_mismatch'
        assert r.json['message'] and r.json['findings'] == []

    newer = world.draft('mcp_registry', aid, dict(MCP_FIELDS, description=DESC), entry_id=eid,
                        evidence={})
    assert newer['result'] != 'pass' and newer['findings']
    r = world.export(draft['id'], draft['content_hash'])
    assert r.json['reason'] == 'stale_revision'
    current = world.item('mcp_registry', aid)['draft']
    r = world.export(current['id'], current['content_hash'])
    assert r.status_code == 409 and r.json['reason'] == newer['result']
    assert r.json['findings'] == newer['findings']
    assert all(f['field'] and f['rule_id'] for f in r.json['findings'])
    assert current['lint']['result'] == newer['result']


def test_recheck_appends_a_result_and_leaves_the_draft_alone(world):
    aid, _eid, draft = world.ready_mcp()
    before = world.document()
    out = world.ok('POST', f'/drafts/{draft["id"]}/recheck',
                   {'checklist_revision': world.rev()})
    assert out['result'] == 'pass'
    after = world.document()
    assert after['revisions'] == before['revisions']
    assert len(after['lint_results']) == len(before['lint_results']) + 1


def test_stale_edits_conflict_and_lose_nothing(world):
    aid, eid, draft = world.ready_mcp()
    stale = world.rev() - 1
    before = world.record().read_bytes()
    calls = (
        ('PUT', '/artifacts', {'artifacts': [SERVER]}),
        ('PUT', '/requirements', {'surface_id': 'mcp_registry', 'artifact_id': aid,
                                  'answers': {'published': False}}),
        ('POST', '/evidence', {'excerpt': DESC, 'source_url': DOCS,
                               'source_kind': 'owner_provided', 'field_bindings': []}),
        ('POST', '/drafts', {'entry_id': eid, 'fields': MCP_FIELDS, 'field_evidence': {}}),
        ('POST', f'/drafts/{draft["id"]}/recheck', {}),
        ('POST', '/outcomes', {'entry_id': eid, 'revision_id': draft['id'],
                               'content_hash': draft['content_hash'], 'outcome': 'submitted',
                               'passcode': PASSCODE}),
    )
    for method, path, body in calls:
        r = world.call(method, path, dict(body, checklist_revision=stale))
        assert r.status_code == 409, (path, r.json)
        assert r.json['error'] == 'revision_conflict'
        assert r.json['checklist_revision'] == stale + 1
    assert world.record().read_bytes() == before


def test_wrong_project_or_campaign_is_refused(world):
    aid, eid, draft = world.ready_mcp()
    before = world.snapshot()
    good = world.base
    for base in (f'/api/desk/agent-listings/proj2/{world.cid}',
                 f'/api/desk/agent-listings/proj1/{world.other}',
                 '/api/desk/agent-listings/proj1/nope',
                 '/api/desk/agent-listings/nope/' + world.cid):
        world.base = base
        assert world.call('GET').status_code == 404, base
        assert world.call('POST', body={}).status_code == 404
        assert world.call('POST', '/entries', {'surface_id': 'llms_txt'}).status_code == 404
        r = world.export(draft['id'], draft['content_hash'])
        assert r.status_code in (404, 409) and draft['rendered_text'].encode() not in r.data
        r = world.call('POST', '/outcomes', {
            'checklist_revision': 1, 'entry_id': eid, 'revision_id': draft['id'],
            'content_hash': draft['content_hash'], 'outcome': 'submitted',
            'passcode': PASSCODE})
        assert r.status_code == 404
    world.base = good
    assert world.snapshot() == before


def test_a_record_written_before_this_change_still_loads(world):
    from mc.blueprints import desk_agent_routes
    store = desk_agent_routes._store
    store.open_checklist('proj1', world.cid)
    store.open_entry('proj1', world.cid, 'mcp_registry')
    old = world.document()
    assert 'requirement_answers' not in old['checklist']
    assert 'artifacts_declared' not in old['checklist']
    before = world.record().read_bytes()

    out = world.read()
    assert out['exists'] and out['artifacts_declared'] is False
    item = world.item('mcp_registry')
    assert item['status'] == 'needs_information' and item['entry_id']
    assert world.record().read_bytes() == before

    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    assert world.item('mcp_registry', aid)['status'] == 'applicable'
    assert world.read()['artifacts_declared'] is True


def test_nothing_installable_is_not_the_same_as_not_said(world):
    world.ok('POST', body={})
    assert world.surface('mcp_registry')['items'][0]['status'] == 'needs_information'
    world.ok('PUT', '/artifacts', {'checklist_revision': world.rev(), 'artifacts': []})
    assert world.read()['artifacts_declared'] is True
    assert world.surface('mcp_registry')['items'][0]['status'] == 'not_applicable'
    assert world.surface('llms_txt')['items'][0]['status'] == 'needs_information'


# Every claim below has "the" or "and" in it, or is under seven words: see the
# lint's English-word list (`desk_agent_lint_parity.ENGLISH_WORDS`), which holds
# a longer sentence whose only small words are "in" and "a".
HONEST = (
    ('mcp_registry', SERVER, MCP_FIELDS),
    ('claude_plugin_directory', SKILL, {
        'description': 'Atlas Search finds issues in the tracker.',
        'capability': 'It searches issues and returns their titles.',
        'limitations': 'It cannot create or edit issues.'}),
    ('chatgpt_directory', APP, {
        'package_name': 'atlas-app', 'developer_name': 'Atlas',
        'short_description': 'Search issues in the tracker.',
        'long_description': 'Atlas searches the issues in a tracker.'}),
    ('context7', SERVER, {'summary': DESC}),
    ('skills_sh', SKILL, {'summary': 'Atlas Search finds issues in the tracker.'}),
    ('llms_txt', None, {'name': 'Atlas', 'summary': DESC, 'documentation_url': DOCS}),
    ('markdown_for_agents', None, None),
)


@pytest.mark.parametrize('surface_id,artifact,fields', HONEST, ids=[h[0] for h in HONEST])
def test_an_honest_listing_passes_and_exports(world, surface_id, artifact, fields):
    aid = None
    if artifact:
        aid = world.open(artifact)[0]
    else:
        world.ok('POST', body={})
    world.confirm(surface_id, aid)
    assert world.item(surface_id, aid)['status'] == 'applicable'
    if fields is None:
        fields = {}
        for spec in world.surface(surface_id)['fields']:
            if world.item(surface_id, aid)['prefill'][spec['name']] or not spec['required']:
                continue
            fields[spec['name']] = {
                'url': DOCS, 'name': 'Atlas', 'version': '1.2.0',
                'claim': 'Atlas searches issues in a tracker.'}.get(spec['kind'], 'Atlas')
    out = world.draft(surface_id, aid, fields)
    assert out['result'] == 'pass', out['findings']
    draft = world.item(surface_id, aid)['draft']
    assert world.export(draft['id'], draft['content_hash']).data.decode() == draft['rendered_text']


def test_outcomes_are_recorded_as_reported_by_the_user(world):
    aid, eid, draft = world.ready_mcp()

    def report(**more):
        body = {'checklist_revision': world.rev(), 'entry_id': eid, 'revision_id': draft['id'],
                'content_hash': draft['content_hash'], 'passcode': PASSCODE, **more}
        return world.call('POST', '/outcomes', body, headers=ORIGIN)

    r = report(outcome='submitted', reported_by='agent', created_at='invented')
    assert r.status_code == 201, r.json
    first = r.json['submission_id']
    item = world.item('mcp_registry', aid)
    assert item['outcome'] == 'submitted' and item['outcome_basis'] == 'user_reported'
    event = item['outcome_history'][0]
    assert event['reported_by'] == 'human' and event['created_at'] != 'invented'
    assert PASSCODE not in world.record().read_text(encoding='utf-8')

    assert report(outcome='listed', listing_url='https://registry.example.com/atlas',
                  supersedes=first).status_code == 201
    item = world.item('mcp_registry', aid)
    assert item['outcome'] == 'listed' and len(item['outcome_history']) == 2

    r = report(outcome='submitted', content_hash='0' * 64)
    assert r.status_code == 409 and r.json['error'] == 'hash_mismatch'


def test_an_outcome_cannot_name_text_that_never_passed(world):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    eid = world.entry('mcp_registry', aid)
    out = world.draft('mcp_registry', aid, MCP_FIELDS, entry_id=eid, evidence={})
    assert out['result'] != 'pass'
    draft = world.item('mcp_registry', aid)['draft']
    r = world.call('POST', '/outcomes', {
        'checklist_revision': world.rev(), 'entry_id': eid, 'revision_id': draft['id'],
        'content_hash': draft['content_hash'], 'outcome': 'submitted', 'passcode': PASSCODE})
    assert r.status_code == 409 and r.json['error'] == 'never_passed'
    assert world.document()['submission_events'] == []


def test_every_route_leaves_the_campaign_record_alone(world):
    before = world.desk_record()
    aid, eid, draft = world.ready_mcp()
    world.ok('POST', f'/drafts/{draft["id"]}/recheck', {'checklist_revision': world.rev()})
    assert world.export(draft['id'], draft['content_hash']).status_code == 200
    world.ok('POST', '/outcomes', {
        'checklist_revision': world.rev(), 'entry_id': eid, 'revision_id': draft['id'],
        'content_hash': draft['content_hash'], 'outcome': 'submitted', 'passcode': PASSCODE})
    world.read()
    assert world.desk_record() == before
    touched = {p.split('\\')[0].split('/')[0] for p in world.snapshot()}
    assert touched <= {'data', 'local_auth.json'}
    data = {p.name for p in (world.root / 'data').iterdir()}
    assert data <= {'desk.json', 'desk.json.lock', 'desk_agent', 'projects'}
    assert list((world.root / 'data' / 'projects').iterdir()) == []


def test_server_mounts_the_routes():
    import server
    rules = {(m, r.rule) for r in server.app.url_map.iter_rules() for m in r.methods}
    base = '/api/desk/agent-listings/<project_id>/<campaign_id>'
    for method, tail in (('GET', ''), ('POST', ''), ('PUT', '/artifacts'),
                         ('PUT', '/requirements'), ('POST', '/evidence'), ('POST', '/entries'),
                         ('POST', '/drafts'), ('POST', '/drafts/<revision_id>/recheck'),
                         ('GET', '/drafts/<revision_id>/export'), ('POST', '/outcomes')):
        assert (method, base + tail) in rules


def test_export_reassesses_and_does_not_trust_the_stored_status(world):
    """A record whose entry says applicable while its answers are gone, as after
    a surface gains a requirement."""
    aid, eid, draft = world.ready_mcp()
    doc = world.document()
    doc['checklist']['requirement_answers'] = {}
    assert doc['entries'][eid]['applicability'] == 'applicable'
    world.record().write_text(json.dumps(doc), encoding='utf-8')
    r = world.export(draft['id'], draft['content_hash'])
    assert r.status_code == 409 and r.json['reason'] == 'entry_not_applicable'
    assert world.item('mcp_registry', aid)['status'] == 'needs_information'
    assert world.item('mcp_registry', aid)['preparation'] == 'needs_information'


def test_the_stored_status_is_rewritten_in_the_same_write(world):
    """The export gate reads the stored status, so it must never lag."""
    aid = world.open(SERVER)[0]
    eid = world.entry('mcp_registry', aid)

    def stored():
        return world.document()['entries'][eid]['applicability']

    assert stored() == 'needs_information'
    world.confirm('mcp_registry', aid)
    assert stored() == 'applicable'
    world.answer('mcp_registry', aid, {'published': False})
    assert stored() == 'needs_information'
    world.answer('mcp_registry', aid, {'published': True})
    world.ok('PUT', '/artifacts', {'checklist_revision': world.rev(),
                                   'artifacts': [dict(APP, id=aid)]})
    assert stored() == 'not_applicable'
