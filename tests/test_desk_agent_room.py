"""MC-1151 security review, finding 2: agent writes must not leave the owner
unable to save. Past `AGENT_RECORD_BYTES` only a person may add to a record."""
from __future__ import annotations

import pytest

from mc import caller_attribution
from mc import desk_agent_schema as S
from tests.desk_agent_routes_world import MCP_FIELDS, World


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def as_agent(monkeypatch):
    match = caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'some-agent')
    monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *_: match)


def writes(world, eid, draft):
    """The three writes an agent may call, each with what it needs to succeed."""
    return {
        'entries': ('/entries', lambda: {'surface_id': 'llms_txt'}),
        'drafts': ('/drafts', lambda: {
            'checklist_revision': world.rev(), 'entry_id': eid, 'fields': MCP_FIELDS,
            'field_evidence': draft['field_evidence']}),
        'recheck': (f"/drafts/{draft['id']}/recheck",
                    lambda: {'checklist_revision': world.rev()}),
    }


@pytest.fixture
def full(world, monkeypatch):
    """A record that has just reached the (lowered) limit for agents."""
    _aid, eid, draft = world.ready_mcp()
    monkeypatch.setattr(S, 'AGENT_RECORD_BYTES', world.record().stat().st_size)
    return world, eid, draft


@pytest.mark.parametrize('name', ['entries', 'drafts', 'recheck'])
@pytest.mark.parametrize('how', ['plain', 'with_origin'])
def test_an_agent_cannot_add_to_a_large_record(full, monkeypatch, name, how):
    world, eid, draft = full
    path, body = writes(world, eid, draft)[name]
    body = body()
    before = world.record().read_bytes()
    if how == 'with_origin':
        as_agent(monkeypatch)
    r = world.call('POST', path, body, **({'headers': {}} if how == 'plain' else {}))
    assert r.status_code == 409 and r.json['error'] == 'record_full_for_agents', r.json
    assert 'A person at the Clayrune dashboard can still continue.' in r.json['message']
    assert world.record().read_bytes() == before


@pytest.mark.parametrize('name', ['entries', 'drafts', 'recheck'])
def test_a_person_can_still_save(full, name):
    world, eid, draft = full
    path, body = writes(world, eid, draft)[name]
    before = world.record().stat().st_size
    world.ok('POST', path, body())
    assert world.record().stat().st_size > before


@pytest.mark.parametrize('name', ['entries', 'drafts', 'recheck'])
def test_below_the_limit_an_agent_still_writes(world, monkeypatch, name):
    _aid, eid, draft = world.ready_mcp()
    monkeypatch.setattr(S, 'AGENT_RECORD_BYTES', world.record().stat().st_size + 1)
    path, body = writes(world, eid, draft)[name]
    world.ok('POST', path, body(), headers={})


def test_no_draft_is_deleted_and_reading_still_works(full):
    world, _eid, draft = full
    assert world.call('GET', headers={}).status_code == 200
    assert draft['id'] in world.document()['revisions']
    assert world.export(draft['id'], draft['content_hash']).status_code == 200


def test_the_published_limits():
    assert (S.AGENT_RECORD_BYTES, S.MAX_RECORD_BYTES) == (4 * 1024 * 1024, 8 * 1024 * 1024)
