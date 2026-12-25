"""MC-1151 P4b: the two read-only fields the Agent listings screen added to the read.

`rule_labels` (what a finding id means, in words) and `passed_drafts` (the drafts
an outcome may name). Real routes, store and lint gate.
"""
from __future__ import annotations

import pytest

from mc import desk_agent_lint, desk_agent_lint_parity
from mc.desk_agent_listing_view import RULE_LABELS
from tests.desk_agent_routes_world import ATTACK, MCP_FIELDS, World


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_every_rule_id_the_check_can_report_has_words(world):
    import inspect
    import re
    from mc import desk_agent_lint_rules
    source = ''.join(inspect.getsource(m) for m in
                     (desk_agent_lint, desk_agent_lint_parity, desk_agent_lint_rules))
    reported = set(re.findall(r"['\"](A0\d)['\"]", source))
    assert reported and reported <= set(RULE_LABELS)
    world.open()
    assert world.read()['rule_labels'] == RULE_LABELS


def test_passed_drafts_lists_only_drafts_that_passed_newest_first_and_no_text(world):
    aid, entry_id, first = world.ready_mcp()
    held = world.draft('mcp_registry', aid, dict(MCP_FIELDS, description=ATTACK),
                       entry_id=entry_id)
    assert held['result'] != 'pass'
    item = world.item('mcp_registry', aid)
    assert [d['id'] for d in item['passed_drafts']] == [first['id']]
    assert set(item['passed_drafts'][0]) == {'id', 'number', 'content_hash', 'created_at'}

    again = world.draft('mcp_registry', aid, MCP_FIELDS, entry_id=entry_id)
    assert again['result'] == 'pass'
    item = world.item('mcp_registry', aid)
    assert [d['id'] for d in item['passed_drafts']] == [again['revision_id'], first['id']]


def test_a_listing_not_started_has_no_passed_drafts(world):
    world.open()
    assert all(i['passed_drafts'] == [] for s in world.read()['surfaces'] for i in s['items'])
