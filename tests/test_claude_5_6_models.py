"""Claude Opus 5.6 and Sonnet 5.6: every list knows them, the upgrade gate sees
Claude models through the CLI's own model list, and the API-credits request has
nothing the 5.6 models refuse."""
import json

import pytest

from mc import api_credits_budget as budget
from mc import api_credits_offload as offload
from mc import api_credits_transport as transport
from mc import claude_cli_min_version as min_cli
from mc import claude_model_catalog as catalog
from mc import model_upgrade as mu
from mc import rollover_model_table as table
from mc.agent_runtime import ClaudeRuntime, get_runtime
from mc.blueprints import agent_routes

NEW = [('claude-opus-5-6', 'claude-opus-5-5', 'best', 'opus'),
       ('claude-sonnet-5-6', 'claude-sonnet-5-5', 'balanced', 'sonnet')]


def _live(monkeypatch, tmp_path, rows):
    folder = tmp_path / 'model-catalog'
    folder.mkdir(exist_ok=True)
    (folder / 'acct-cc.json').write_text(json.dumps(
        {'catalog': {'config': {'models': rows}}}), encoding='utf-8')
    monkeypatch.setattr(catalog, 'catalog_dir', lambda: folder)


def _row(model, name, section='main'):
    return {'id': model, 'name': name, 'section': section}


@pytest.mark.parametrize('new,old,tier,alias', NEW)
def test_every_list_knows_the_new_model(new, old, tier, alias):
    assert get_runtime('claude').catalog_head_for(tier) == new
    assert new in agent_routes._AUTO_MODEL_VALID.values()
    assert offload.MODEL_ALIASES[alias] == new
    assert budget.PRICE_TABLE[new] == budget.PRICE_TABLE[old]
    prices = ('window_tokens', 'input_price', 'cache_read_price', 'cache_write_price')
    assert [table.MODEL_TABLE[new][k] for k in prices] == [table.MODEL_TABLE[old][k] for k in prices]
    assert table.MODEL_TABLE[new]['growth_source'] == 'family'   # not measured yet


@pytest.mark.parametrize('new,old,tier,alias', NEW)
def test_an_older_cli_is_not_handed_the_new_model(new, old, tier, alias):
    assert min_cli.gate_model(new, '2.1.353 (Claude Code)')[0] == ''
    assert min_cli.gate_model(new, '2.1.354 (Claude Code)') == (new, '')


# ── the CLI's own model list ─────────────────────────────────────────────────

def test_no_list_file_means_no_live_source():
    assert get_runtime('claude').discover_models() is None
    assert get_runtime('claude').model_choices() == ClaudeRuntime.MODEL_CHOICES


@pytest.mark.parametrize('text', ['', '[]', '{"catalog": {}}', '{"catalog": {"config": {"models": [1]}}}'])
def test_a_list_with_another_shape_is_no_live_source(monkeypatch, tmp_path, text):
    (tmp_path / 'x-cc.json').write_text(text, encoding='utf-8')
    monkeypatch.setattr(catalog, 'catalog_dir', lambda: tmp_path)
    assert get_runtime('claude').discover_models() is None


def test_a_model_we_do_not_know_yet_goes_above_its_family(monkeypatch, tmp_path):
    _live(monkeypatch, tmp_path, [
        _row('claude-opus-5-8', 'Opus 5.8'), _row('claude-opus-5-7', 'Opus 5.7'),
        _row('claude-opus-5-6', 'Opus 5.6'), _row('claude-opus-4-8', 'Opus 4.8', 'overflow'),
        _row('claude-sonnet-4-6', 'Sonnet 4.6', 'deprecated'), _row('claude-nova-1', 'Nova 1')])
    rt = get_runtime('claude')
    ids = [m for m, _ in rt.model_choices()]
    at = ids.index('claude-opus-5-6')
    assert ids[at - 2:at] == ['claude-opus-5-8', 'claude-opus-5-7']
    assert len(ids) == len(ClaudeRuntime.MODEL_CHOICES) + 2   # retired and unknown lines stay out
    assert mu.discovery_report()['claude'][:3] == ['claude-opus-5-8', 'claude-opus-5-7', 'claude-opus-5-6']


# ── the upgrade gate ─────────────────────────────────────────────────────────

@pytest.fixture
def prices(monkeypatch, tmp_path):
    monkeypatch.setattr(mu, 'clayrune_home', lambda: tmp_path)
    for new, old, _tier, _alias in NEW:
        cost = budget.PRICE_TABLE[new][0]
        mu.set_price('claude', new, cost['input'], cost['output'])
        mu.set_price('claude', old, cost['input'], cost['output'])


@pytest.mark.parametrize('new,old,tier,alias', NEW)
def test_a_5_5_pin_moves_at_the_same_price(monkeypatch, prices, new, old, tier, alias):
    monkeypatch.setattr(min_cli, 'installed_version', lambda *a, **k: '2.1.354 (Claude Code)')
    decision = mu.evaluate_pin('claude', old)
    assert (decision.action, decision.new_model) == ('upgrade', new)


def test_a_pin_stays_while_the_cli_is_too_old(monkeypatch, prices):
    monkeypatch.setattr(min_cli, 'installed_version', lambda *a, **k: '2.1.353 (Claude Code)')
    decision = mu.evaluate_pin('claude', 'claude-opus-5-5')
    assert (decision.action, decision.reason) == ('no_change', 'cli_too_old')


# ── the API-credits request ──────────────────────────────────────────────────

class _Reply:
    status_code = 200

    def json(self):
        return {'model': 'claude-opus-5-6', 'stop_reason': 'end_turn',
                'content': [{'type': 'thinking', 'thinking': '', 'signature': 's'},
                            {'type': 'text', 'text': 'answer'}],
                'usage': {'input_tokens': 5, 'output_tokens': 7}}


@pytest.mark.parametrize('new,old,tier,alias', NEW)
def test_the_request_has_nothing_the_new_models_refuse(new, old, tier, alias):
    """Both refuse an edited conversation, disabled thinking and prefill. One
    fresh user message and no other field cannot be any of those; and the reply
    may start with a thinking block, which is not text."""
    sent = {}
    result = transport.send(api_key='k', model=new, user_text='hello',
                            post=lambda url, **kw: sent.update(kw['json']) or _Reply())
    assert sent == {'model': new, 'max_tokens': transport.DEFAULT_MAX_TOKENS,
                    'messages': [{'role': 'user', 'content': 'hello'}]}
    assert (result.ok, result.text) == (True, 'answer')
