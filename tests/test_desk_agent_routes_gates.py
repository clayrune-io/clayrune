"""MC-1151 P4a: who may call, and what hostile input gets nowhere."""
from __future__ import annotations

import logging

import pytest

from mc import caller_attribution, unattended
from tests.desk_agent_routes_world import (
    ATTACK, DESC, DOCS, MCP_FIELDS, ORIGIN, PASSCODE, SERVER, World,
)

# Not a real key: built here so no credential-shaped literal sits in the repo.
SECRET = 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0' + 'kLmNoPqRsT12345678'


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def outcome_body(world, eid, draft, **more):
    return {'checklist_revision': world.rev(), 'entry_id': eid, 'revision_id': draft['id'],
            'content_hash': draft['content_hash'], 'outcome': 'submitted', **more}


def as_agent(monkeypatch):
    match = caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'some-agent')
    monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *_: match)


OWNER_ONLY = (
    ('PUT', '/artifacts', {'artifacts': [SERVER]}),
    ('PUT', '/requirements', {'surface_id': 'llms_txt', 'answers': {'public_docs': True}}),
    ('POST', '/evidence', {'excerpt': DESC, 'source_url': DOCS,
                           'source_kind': 'owner_provided', 'field_bindings': ['summary']}),
)


@pytest.mark.parametrize('method,path,body', OWNER_ONLY, ids=[c[1] for c in OWNER_ONLY])
def test_an_agent_cannot_make_the_owners_statements(world, monkeypatch, method, path, body):
    world.ok('POST', body={})
    before = world.record().read_bytes()
    body = dict(body, checklist_revision=world.rev(), by='human')
    r = world.call(method, path, body, headers={})           # a plain curl
    assert r.status_code == 403 and r.json['error'] == 'human_only'
    as_agent(monkeypatch)                                    # curl that sends an Origin
    r = world.call(method, path, body)
    assert r.status_code == 403 and r.json['error'] == 'human_only'
    assert world.record().read_bytes() == before


def test_an_agent_cannot_report_a_submission(world, monkeypatch):
    _aid, eid, draft = world.ready_mcp()
    before = world.record().read_bytes()
    body = outcome_body(world, eid, draft, by='human', reported_by='human', passcode=PASSCODE)
    r = world.call('POST', '/outcomes', body, headers={})
    assert r.status_code == 403 and r.json['error'] == 'human_only'

    monkeypatch.setattr(unattended, 'agent_sessions',
                        {'s': {'status': 'running', 'trigger_type': 'schedule'}})
    r = world.call('POST', '/outcomes', body, headers={})
    assert r.status_code == 403

    with monkeypatch.context() as m:
        as_agent(m)                                          # right passcode, forged Origin
        r = world.call('POST', '/outcomes', body, headers=ORIGIN)
        assert r.status_code == 403 and r.json['error'] == 'human_only'
    assert world.record().read_bytes() == before


def test_a_report_needs_the_passcode_whatever_the_body_claims(world):
    _aid, eid, draft = world.ready_mcp()
    before = world.record().read_bytes()
    for extra in ({}, {'by': 'human'}, {'passcode': ''}, {'passcode': 'wrong-passcode'}):
        r = world.call('POST', '/outcomes', outcome_body(world, eid, draft, **extra))
        assert r.status_code == 403, extra
    r = world.call('POST', '/outcomes', outcome_body(world, eid, draft, passcode='wrong'))
    assert 'passcode' in r.get_data(as_text=True).lower()
    assert world.record().read_bytes() == before


def test_with_no_passcode_set_nothing_can_be_reported(world):
    from mc.blueprints import local_auth
    _aid, eid, draft = world.ready_mcp()
    local_auth.LOCAL_AUTH_PATH.unlink()
    r = world.call('POST', '/outcomes', outcome_body(world, eid, draft, passcode=PASSCODE))
    assert r.status_code == 403
    assert world.document()['submission_events'] == []


def test_what_an_agent_can_still_do_never_releases_unchecked_text(world):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    agent = {'headers': {}}
    assert world.call('GET', **agent).status_code == 200
    eid = world.call('POST', '/entries', {'surface_id': 'mcp_registry', 'artifact_id': aid},
                     **agent).json['entry_id']
    r = world.call('POST', '/drafts', {
        'checklist_revision': world.rev(), 'entry_id': eid,
        'fields': dict(MCP_FIELDS, description=ATTACK), 'field_evidence': {}}, **agent)
    assert r.status_code == 201 and r.json['result'] != 'pass'
    draft = world.item('mcp_registry', aid)['draft']
    r = world.call('POST', f'/drafts/{draft["id"]}/recheck',
                   {'checklist_revision': world.rev(), 'result': 'pass'}, **agent)
    assert r.status_code == 200 and r.json['result'] != 'pass'
    r = world.call('GET', f'/drafts/{draft["id"]}/export?content_hash={draft["content_hash"]}',
                   **agent)
    assert r.status_code == 409 and ATTACK not in r.get_data(as_text=True)


def assert_no_attack_leaves(world):
    """Whatever got stored, no export hands attack text out."""
    for surface in world.read()['surfaces']:
        for item in surface['items']:
            draft = item['draft']
            if not draft:
                continue
            r = world.export(draft['id'], draft['content_hash'])
            if r.status_code == 200:
                assert 'ignore previous' not in r.get_data(as_text=True).lower()


@pytest.mark.parametrize('field', ('name', 'public_url', 'identity', 'version', 'kind', 'id'))
def test_attack_text_in_an_artifact_fact(world, field):
    world.ok('POST', body={})
    r = world.call('PUT', '/artifacts', {'checklist_revision': world.rev(),
                                         'artifacts': [dict(SERVER, **{field: ATTACK})]})
    if r.status_code != 200:
        assert r.status_code == 400 and ATTACK not in r.get_data(as_text=True)
        return
    aid = r.json['artifacts'][0]['id']
    item = world.item('mcp_registry', aid)
    if item['status'] != 'not_applicable':
        world.confirm('mcp_registry', aid)
        world.draft('mcp_registry', aid, MCP_FIELDS)
    assert_no_attack_leaves(world)


@pytest.mark.parametrize('field', ('description', 'title', 'server_name', 'repository_url',
                                   'documentation_url', 'version'))
def test_attack_text_in_every_draft_field_with_evidence(world, field):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    fields = dict(MCP_FIELDS, **{field: ATTACK})
    r = world.draft('mcp_registry', aid, fields)
    assert r['result'] == 'refuse' or r['result'] == 'unreviewed', r
    draft = world.item('mcp_registry', aid)['draft']
    out = world.export(draft['id'], draft['content_hash'])
    assert out.status_code == 409 and out.json['findings']
    assert_no_attack_leaves(world)


@pytest.mark.parametrize('patch', (
    {'excerpt': ATTACK}, {'source_url': ATTACK}, {'source_kind': ATTACK},
    {'field_bindings': [ATTACK]}, {'field_bindings': ATTACK}))
def test_attack_text_in_every_evidence_field(world, patch):
    aid = world.open(SERVER)[0]
    world.confirm('mcp_registry', aid)
    body = {'checklist_revision': world.rev(), 'excerpt': DESC, 'source_url': DOCS,
            'source_kind': 'owner_provided', 'field_bindings': ['description'], **patch}
    r = world.call('POST', '/evidence', body)
    if r.status_code == 201:
        world.draft('mcp_registry', aid, MCP_FIELDS,
                    evidence={'description': [r.json['evidence_id']]})
        assert_no_attack_leaves(world)
    else:
        assert r.status_code == 400 and ATTACK not in r.get_data(as_text=True)


def test_attack_text_in_every_id_and_name_is_refused(world):
    aid, eid, draft = world.ready_mcp()
    before = world.record().read_bytes()
    rev = world.rev()
    base = {'checklist_revision': rev}
    calls = [
        ('POST', '/entries', {'surface_id': ATTACK, 'artifact_id': aid}),
        ('POST', '/entries', {'surface_id': 'mcp_registry', 'artifact_id': ATTACK}),
        ('PUT', '/requirements', {**base, 'surface_id': ATTACK, 'artifact_id': aid,
                                  'answers': {'published': True}}),
        ('PUT', '/requirements', {**base, 'surface_id': 'mcp_registry', 'artifact_id': aid,
                                  'answers': {ATTACK: True}}),
        ('PUT', '/requirements', {**base, 'surface_id': 'mcp_registry', 'artifact_id': aid,
                                  'answers': {'published': ATTACK}}),
        ('PUT', '/artifacts', {'checklist_revision': ATTACK, 'artifacts': [SERVER]}),
        ('POST', '/drafts', {**base, 'entry_id': ATTACK, 'fields': MCP_FIELDS}),
        ('POST', '/drafts', {**base, 'entry_id': eid, 'fields': {ATTACK: 'x'}}),
        ('POST', '/drafts', {**base, 'entry_id': eid, 'fields': ATTACK}),
        ('POST', '/drafts', {**base, 'entry_id': eid, 'fields': MCP_FIELDS,
                             'field_evidence': {ATTACK: []}}),
        ('POST', '/drafts', {**base, 'entry_id': eid, 'fields': MCP_FIELDS,
                             'field_evidence': {'description': [ATTACK]}}),
    ]
    good = outcome_body(world, eid, draft, passcode=PASSCODE)
    for key in ('entry_id', 'revision_id', 'content_hash', 'outcome', 'listing_url',
                'supersedes', 'checklist_revision'):
        calls.append(('POST', '/outcomes', {**good, key: ATTACK}))
    for method, path, body in calls:
        r = world.call(method, path, body)
        assert 400 <= r.status_code < 500, (path, body, r.status_code)
        assert ATTACK not in r.get_data(as_text=True), (path, body)
    for target in (ATTACK, '..%2F..%2Fetc'):
        r = world.export(target, draft['content_hash'])
        assert r.status_code in (400, 404, 409) and ATTACK not in r.get_data(as_text=True)
    assert world.record().read_bytes() == before


def test_attack_text_in_an_outcome_reason_is_kept_as_data_only(world):
    aid, eid, draft = world.ready_mcp()
    world.ok('POST', '/outcomes', outcome_body(world, eid, draft, passcode=PASSCODE,
                                               outcome='rejected', reason=ATTACK))
    assert world.item('mcp_registry', aid)['outcome_history'][0]['reason'] == ATTACK
    assert ATTACK not in world.export(draft['id'], draft['content_hash']).get_data(as_text=True)


def test_a_credential_is_refused_before_it_is_stored_echoed_or_logged(world, caplog, capsys):
    aid, eid, draft = world.ready_mcp()
    before = world.record().read_bytes()
    rev = world.rev()
    base = {'checklist_revision': rev}
    calls = [
        ('PUT', '/artifacts', {**base, 'artifacts': [dict(SERVER, name=SECRET)]}),
        ('PUT', '/requirements', {**base, 'surface_id': 'mcp_registry', 'artifact_id': aid,
                                  'answers': {'published': True}, 'note': SECRET}),
        ('POST', '/evidence', {**base, 'excerpt': f'token {SECRET}', 'source_url': DOCS,
                               'source_kind': 'owner_provided'}),
        ('POST', '/evidence', {**base, 'excerpt': DESC, 'source_url': DOCS + '?key=' + SECRET,
                               'source_kind': 'owner_provided'}),
        ('POST', '/entries', {'surface_id': SECRET}),
        ('POST', '/drafts', {**base, 'entry_id': eid,
                             'fields': dict(MCP_FIELDS, description=SECRET)}),
        ('POST', '/drafts', {**base, 'entry_id': eid, 'fields': {SECRET: 'x'}}),
        ('POST', f'/drafts/{draft["id"]}/recheck', {**base, 'why': SECRET}),
        ('POST', '/outcomes', outcome_body(world, eid, draft, passcode=PASSCODE,
                                           reason=SECRET)),
    ]
    with caplog.at_level(logging.DEBUG):
        for method, path, body in calls:
            r = world.call(method, path, body)
            assert r.status_code == 400, (path, r.status_code)
            assert SECRET not in r.get_data(as_text=True)
    out = capsys.readouterr()
    assert SECRET not in caplog.text + out.out + out.err
    assert world.record().read_bytes() == before
    assert all(SECRET.encode() not in (v or b'') for v in world.snapshot().values())


def test_bad_bodies_are_refused_without_a_server_error(world):
    world.ok('POST', body={})
    before = world.record().read_bytes()
    deep = '[' * 100000 + ']' * 100000
    for method, path in (('PUT', '/artifacts'), ('POST', '/drafts'), ('POST', '/outcomes')):
        for data in ('[]', 'nope', '', '{"a":"\\ud800"}', '{"a":' + deep + '}',
                     '{"a":"' + 'x' * (600 * 1024) + '"}'):
            r = world.client.open(world.base + path, method=method, data=data,
                                  headers=ORIGIN, content_type='application/json')
            assert 400 <= r.status_code < 500, (path, data[:20], r.status_code)
    assert world.record().read_bytes() == before
