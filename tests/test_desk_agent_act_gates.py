"""U2: the registry cannot reach a gate (contract 4.4).

Row 17 of the contract is the reason this exists: the library does not refuse
`needs_review`, so what keeps the agent from submitting a post for review is what
these modules offer and call. This reads the source of every module in the package
and fails if one reaches something that approves, submits, publishes, starts,
spends, or touches an account or a key."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from mc import desk_agent_act
from mc.desk_agent_act import registry

PACKAGE = Path(desk_agent_act.__file__).parent
SOURCES = {p.stem: ast.parse(p.read_text(encoding='utf-8')) for p in sorted(PACKAGE.glob('*.py'))}

# What each library module may be asked for from here. Anything else fails the test.
ALLOWED = {
    'mc.desk_pieces': {'PieceError', 'update_piece', 'update_version', 'create_piece', 'add_version', 'add_asset',
                       'remove_asset', 'delete_piece', '_delete_piece_locked', 'APPROVED_STATES', 'SENT_STATES'},
    'mc.desk_piece_duplicate': {'duplicate_post', '_DISCARDABLE'},
    'mc.desk_suggestion_pieces': {'materialize'},
    'mc.desk_version_discard': {'discard_version'},
    'mc.desk': {'_store_lock', '_read_store', '_write_store', '_new_id', '_parse_dt', 'v1_campaign', 'v1_accounts',
                'delete_campaign'},     # delete_campaign: only to undo a draft campaign the agent itself just made
    # The campaign actions write through the v1 create/patch the routes use, never `desk.update_campaign` (state, `how`, term).
    'mc.desk_campaign_v1_write': {'create', 'patch', 'WriteRefused'},
    'mc.desk_schedule_rule': {'_zone'},
}
# Never imported, whatever for.
FORBIDDEN_MODULES = {'mc.desk_autopilot', 'mc.desk_engines', 'mc.desk_accounts', 'mc.secrets_store', 'mc.desk_tick',
                     'mc.desk_release_stamp', 'mc.desk_withdrawal', 'mc.desk_spend_guard'}
# Never a string the code could hand to a library: the states and fields that are the person's.
FORBIDDEN_STRINGS = {'needs_review', 'in_review', 'draft_status', 'approved', 'scheduled', 'sending', 'submitted',
                     'verified_published', 'archived', 'skipped'}
FORBIDDEN_NAMES = {'approve_version', 'transition_version', 'start_campaign', 'approve_campaign', 'renew_campaign',
                   'activate', 'submit_job', 'hold_drafts_for_review', 'require_review', 'archive_piece',
                   'create_account', 'update_account', 'delete_account', 'update_campaign', 'set_project_state'}


def _imports(tree: ast.AST) -> dict:
    """alias -> real module path for `from mc import x as y` and `import mc.x as y`."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'mc':
            for a in node.names:
                out[a.asname or a.name] = f'mc.{a.name}'
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('mc.'):
            for a in node.names:
                out[a.asname or a.name] = f'{node.module}.{a.name}'
    return out


@pytest.mark.parametrize('name', sorted(SOURCES))
def test_module_reaches_only_what_it_may(name):
    tree = SOURCES[name]
    aliases = _imports(tree)
    assert not set(aliases.values()) & FORBIDDEN_MODULES, f'{name} imports a gate module'
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            module = aliases[node.value.id]
            if module in ALLOWED:
                assert node.attr in ALLOWED[module], f'{name} calls {module}.{node.attr}'
        if isinstance(node, (ast.Name, ast.Attribute)):
            ident = node.id if isinstance(node, ast.Name) else node.attr
            assert ident not in FORBIDDEN_NAMES, f'{name} reaches {ident}'
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in FORBIDDEN_STRINGS:
            pytest.fail(f'{name} names the {node.value!r} state')


def test_state_action_offers_only_draft_and_planned():
    from mc.desk_agent_act import set_state
    assert set_state.STATES == ('drafting', 'planned')


@pytest.mark.parametrize('verb', [
    'approve', 'approve_version', 'publish', 'submit', 'submit_for_review', 'send_for_review', 'start_campaign',
    'renew_campaign', 'activate_autopilot', 'confirm_autopilot', 'render', 'submit_render', 'connect_account',
    'create_account', 'delete_account', 'set_secret', 'mark_posted', 'reply_to_comment', 'archive', 'trash',
    'delete_piece', 'pause'])
def test_no_gate_verb_is_registered(verb):
    assert registry.get(verb) is None and verb not in registry.VERBS


def test_every_registered_verb_has_a_module_with_usage_apply_and_undo():
    for verb in registry.VERBS:
        mod = registry.get(verb)
        assert mod is not None and mod.USAGE.startswith('{"verb": "' + verb + '"')
        assert callable(mod.apply) and callable(mod.undo)
    assert {p for p in SOURCES} >= set(registry.VERBS)
