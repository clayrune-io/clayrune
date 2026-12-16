"""A Desk-launched Claude child refuses messages from other Claude sessions (B1H).

The live probe behind this (CLI 2.1.337): with `crossSessionInbound` unset a
child took a peer message both busy and idle; with "refuse" neither reached its
stream or transcript. These tests pin the half Clayrune owns: every Claude
launch of a Desk child carries that setting, no other launch changes, and a
child that cannot be fenced is not started.
"""

import ast
import contextlib
import json
from pathlib import Path

import pytest

from mc import agent_runtime, claude_cli_min_version, desk_peer_fence, launch_marker, state
from mc import desk_dispatch_launch as launch
from mc import desk_dispatch_owner as owners
from mc import desk_peer_fence_verified as verified
from tests.test_launch_marker import env  # noqa: F401  (real spawn paths, fake Popen)

ROOT = Path(__file__).resolve().parent.parent
SINK = owners.Owner('campaign', 'c1').sink
STAMP = launch._stamp('p1', SINK)
HOOKS = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': []}]}}


@pytest.fixture(autouse=True)
def cli(tmp_path, monkeypatch):
    """A fenceable CLI, and generated settings kept out of the real home."""
    probe = {'version': '2.1.337 (Claude Code)', 'calls': 0}

    def installed(*_a, **_kw):
        probe['calls'] += 1
        return probe['version']

    monkeypatch.setattr(claude_cli_min_version, 'installed_version', installed)
    monkeypatch.setattr(desk_peer_fence, 'hooks_dir', lambda: tmp_path / 'hooks')
    monkeypatch.setattr(verified, 'path', lambda: tmp_path / verified.FILENAME)
    return probe


def _settings(cmd):
    return json.loads(Path(cmd[cmd.index('--settings') + 1]).read_text(encoding='utf-8'))


def _refuses(cmd):
    return '--settings' in cmd and _settings(cmd).get('crossSessionInbound') == 'refuse'


def _base_cmd(tmp_path, settings=HOOKS):
    path = tmp_path / 'guard.json'
    path.write_text(json.dumps(settings), encoding='utf-8')
    return ['claude', '--settings', str(path), '--verbose']


# ── the setting ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('session', [
    {'trigger_id': STAMP},
    {'_notify_session': SINK},
    {'spawned_by_session_id': SINK},
    {'_spawned_by': SINK},
    {'dispatched_by_session_id': SINK},
    {'trigger_id': STAMP, '_notify_session': ''},  # after a redirect
], ids=['stamp', 'notify', 'spawned', 'spawned-live', 'dispatched', 'redirected'])
def test_desk_child_refuses_peers_and_keeps_the_guardrail_hooks(tmp_path, session):
    cmd = _base_cmd(tmp_path)
    original = list(cmd)

    fenced = desk_peer_fence.launch_cmd(cmd, session)

    assert _settings(fenced) == {**HOOKS, 'crossSessionInbound': 'refuse'}
    assert cmd == original and _settings(cmd) == HOOKS
    assert [a for i, a in enumerate(fenced) if i != 2] == ['claude', '--settings', '--verbose']


def test_a_command_without_settings_gains_them():
    assert _refuses(desk_peer_fence.launch_cmd(['claude'], {'trigger_id': STAMP}))


@pytest.mark.parametrize('session', [
    None, {}, {'trigger_id': 'schedule-1'},
    {'_notify_session': '640ac9019814', '_spawned_by': '640ac9019814'},
], ids=['none', 'empty', 'scheduled', 'agent-child'])
def test_any_other_session_keeps_the_same_command(tmp_path, cli, session):
    cli['version'] = None  # an ordinary launch must not even ask
    cmd = _base_cmd(tmp_path)

    assert desk_peer_fence.launch_cmd(cmd, session) is cmd
    assert cli['calls'] == 0


@pytest.mark.parametrize('version', ['2.1.336 (Claude Code)', '2.0.999', None, 'claude', '2.1.337-beta'])
def test_a_cli_not_shown_to_honour_the_setting_is_refused(tmp_path, cli, version):
    cli['version'] = version
    with pytest.raises(desk_peer_fence.DeskPeerFenceError, match='2.1.337'):
        desk_peer_fence.launch_cmd(_base_cmd(tmp_path), {'trigger_id': STAMP})


def test_new_cli_needs_its_own_pass_and_failure_withholds_dispatch(tmp_path, cli):
    cli['version'] = '2.1.347 (Claude Code)'
    cmd = _base_cmd(tmp_path, {**HOOKS, 'disableRemoteControl': False})
    with pytest.raises(desk_peer_fence.DeskPeerFenceError, match=r'2\.1\.347.*desk-peer-fence-canary\.py'):
        desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP})

    verified.record((2, 1, 347), True, 'refused')
    settings = _settings(desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP}))
    assert settings == {**HOOKS, 'crossSessionInbound': 'refuse', 'disableRemoteControl': True}
    assert verified.verified((2, 1, 337))
    assert not verified.verified((2, 1, 346))
    assert not verified.verified((2, 1, 348))

    verified.record((2, 1, 347), False, 'timed out')
    with pytest.raises(desk_peer_fence.DeskPeerFenceError, match=r'2\.1\.347.*desk-peer-fence-canary\.py'):
        desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP})


def test_unreadable_settings_are_refused_not_replaced(tmp_path):
    cmd = _base_cmd(tmp_path)
    Path(cmd[2]).write_text('{not json', encoding='utf-8')
    with pytest.raises(desk_peer_fence.DeskPeerFenceError):
        desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP})


def test_an_edited_generated_file_is_rewritten(tmp_path):
    cmd = _base_cmd(tmp_path)
    first = desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP})
    Path(first[2]).write_text('{"crossSessionInbound": "accept"}', encoding='utf-8')

    assert _refuses(desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP}))


def test_the_steward_fence_switch_does_not_switch_this_off(tmp_path, monkeypatch):
    monkeypatch.setattr(launch_marker, '_fence_enabled', lambda: False)
    for trigger in ('manual', 'dispatch'):
        assert _refuses(launch_marker.launch_cmd(
            _base_cmd(tmp_path), trigger, str(tmp_path), session={'trigger_id': STAMP}))


# ── channels and Remote Control ───────────────────────────────────────────

INPUT_SETTINGS = {
    'channels': {'agent_channels': 'plugin:chat@market'},
    'remote-control': {'agent_remote_control': True},
    'both': {'agent_channels': 'plugin:chat@market', 'agent_remote_control': True},
}


def _has_remote_input(cmd):
    return any(a.startswith(('--channels', '--remote-control')) or a == 'plugin:chat@market'
               for a in cmd)


def _built(settings):
    """The command the real builder emits with these settings on."""
    return agent_runtime.get_runtime('claude').build_command(
        channels=settings.get('agent_channels', ''),
        remote_control=settings.get('agent_remote_control', False))


@pytest.mark.parametrize('settings', INPUT_SETTINGS.values(), ids=INPUT_SETTINGS)
def test_desk_child_gets_neither_input_flag(tmp_path, monkeypatch, settings):
    guard = _base_cmd(tmp_path)[2]
    monkeypatch.setattr(agent_runtime, '_guardrail_launch_file', lambda _p: guard)
    cmd = _built(settings)
    assert _has_remote_input(cmd)

    fenced = desk_peer_fence.launch_cmd(cmd, {'trigger_id': STAMP})

    assert not _has_remote_input(fenced) and _refuses(fenced)
    # Nothing else moves: only the two flags go and the settings path changes.
    plain = _built({})
    at = plain.index('--settings') + 1
    assert fenced[:at] + fenced[at + 1:] == plain[:at] + plain[at + 1:]


@pytest.mark.parametrize('tail, kept', [
    (['--remote-control', 'my box', '--verbose'], ['--verbose']),
    (['--remote-control', '--verbose'], ['--verbose']),
    (['--remote-control=my box', 'x'], ['x']),
    (['--channels=plugin:a@m', 'x'], ['x']),
    (['--remote-control-session-name-prefix', 'p'], ['--remote-control-session-name-prefix', 'p']),
], ids=['named', 'bare', 'equals-name', 'equals-channels', 'other-flag'])
def test_flag_shapes(tail, kept):
    out = desk_peer_fence.launch_cmd(['claude', *tail], {'trigger_id': STAMP})

    assert out[:out.index('--settings')] == ['claude', *kept]


@pytest.mark.parametrize('session', [None, {'trigger_id': 'schedule-1'}, {'_notify_session': '640ac9019814'}],
                         ids=['none', 'scheduled', 'agent-child'])
def test_any_other_session_keeps_both_input_flags(session):
    cmd = _built(INPUT_SETTINGS['both'])
    original = list(cmd)

    assert desk_peer_fence.launch_cmd(cmd, session) is cmd
    assert cmd == original and _has_remote_input(cmd)


# ── the real spawn paths ──────────────────────────────────────────────────

@pytest.fixture
def spawn(env, tmp_path):  # noqa: F811
    env['monkeypatch'].setattr(env['ar'], 'DATA_DIR', tmp_path)

    def dispatch(streaming, *, sink, stamp=''):
        env['set_mode'](streaming)
        return env['ar']._dispatch_agent_internal(
            'p1', 'do the thing', trigger_type='dispatch', trigger_id=stamp,
            notify_session=sink, spawned_by=sink)

    env['dispatch'] = dispatch
    return env


@pytest.mark.parametrize('streaming', [False, True], ids=['modeA', 'modeB'])
def test_desk_dispatch_spawns_a_child_that_refuses_peers(spawn, streaming):
    spawn['dispatch'](streaming, sink=SINK, stamp=STAMP)

    assert len(spawn['spawned']) == 1
    assert _refuses(spawn['spawned'][0]['cmd'])


@pytest.mark.parametrize('streaming', [False, True], ids=['modeA', 'modeB'])
def test_an_agent_child_stays_reachable(spawn, cli, streaming):
    """Agent-to-agent peer messages work as before for every non-Desk child."""
    spawn['dispatch'](streaming, sink='640ac9019814')

    cmd = spawn['spawned'][0]['cmd']
    assert '--settings' not in cmd or 'crossSessionInbound' not in _settings(cmd)
    assert cli['calls'] == 0


@pytest.mark.parametrize('source', ['project', 'global'])
@pytest.mark.parametrize('streaming', [False, True], ids=['modeA', 'modeB'])
def test_desk_dispatch_drops_the_input_flags_a_setting_adds(spawn, streaming, source):
    target = spawn['project'] if source == 'project' else state.CONFIG
    for key, value in INPUT_SETTINGS['both'].items():
        spawn['monkeypatch'].setitem(target, key, value)
    # The rig's router returns no flags; this one returns what the settings build.
    ar = spawn['ar']
    spawn['monkeypatch'].setattr(
        ar, '_dispatch_with_routing_parallel',
        lambda p, task, context_builder=None, streaming=False, **_kw: (
            'sonnet', 'auto', ar._build_claude_flags(p, streaming=streaming), 'context', ''))

    spawn['dispatch'](streaming, sink=SINK, stamp=STAMP)
    spawn['dispatch'](streaming, sink='640ac9019814')

    desk, other = (s['cmd'] for s in spawn['spawned'])
    assert not _has_remote_input(desk) and _refuses(desk)
    assert other[other.index('--channels') + 1] == 'plugin:chat@market'
    assert '--remote-control' in other


@pytest.mark.parametrize('streaming', [False, True], ids=['modeA', 'modeB'])
def test_desk_dispatch_starts_nothing_on_an_old_cli(spawn, cli, streaming):
    cli['version'] = '2.1.336'
    with pytest.raises(desk_peer_fence.DeskPeerFenceError):
        spawn['dispatch'](streaming, sink=SINK, stamp=STAMP)

    assert spawn['spawned'] == []


def test_a_follow_up_respawn_keeps_the_refusal(spawn):
    sid = spawn['dispatch'](False, sink=SINK, stamp=STAMP)
    session = spawn['sessions'][sid]
    session['proc']._alive = False
    session['status'] = 'completed'

    spawn['ar']._auto_dispatch_followup(session, 'next')

    assert len(spawn['spawned']) == 2
    assert _refuses(spawn['spawned'][1]['cmd'])


@pytest.mark.parametrize('streaming', [False, True], ids=['modeA', 'modeB'])
def test_a_revival_from_the_log_keeps_the_refusal(spawn, streaming):
    spawn['set_mode'](streaming)
    ar = spawn['ar']
    entry = {'session_id': 'old-sid', 'claude_session_id': 'claude-old', 'trigger_type': 'dispatch',
             'trigger_id': STAMP, 'project_id': 'p1', 'task': 'earlier', 'provider': 'claude'}
    spawn['monkeypatch'].setattr(ar, '_load_agent_log', lambda pid, **k: [entry])
    commands = []

    def stop_at_spawn(cmd, **_kw):
        # A Mode B revival then waits on a stdin writer thread, which this rig
        # does not run. The command is already final here.
        commands.append(cmd)
        raise OSError('spawn stopped by the test')

    spawn['monkeypatch'].setattr(ar, 'spawn_engine_proc', stop_at_spawn)
    with contextlib.suppress(Exception):
        ar._revive_from_agent_log('p1', 'old-sid', 'hello again', spawn['project'])

    assert len(commands) == 1
    assert _refuses(commands[0])


@pytest.mark.parametrize('rel', ['mc/blueprints/agent_routes.py', 'server.py'])
def test_every_claude_launch_names_its_session(rel):
    """A new spawn site that leaves `session=` out would start a reachable
    Desk child; test_launch_marker already requires a launch_cmd per spawn."""
    tree = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == 'launch_cmd']

    assert calls
    assert [n.lineno for n in calls if 'session' not in {k.arg for k in n.keywords}] == []
