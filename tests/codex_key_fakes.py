"""Fakes for the Codex-on-an-API-key tests (docs/CODEX_KEY_BILLING_SPEC.md 11).

Nothing here reads the real vault, reaches the network or starts the real Codex.
`world` gives a test its own data folder, vault, quota answer, clock and Codex
home, plus a stand-in `codex` program that plays a script written by the test and
notes the argv and environment it was started with.
"""
from __future__ import annotations

import json
import sys
import textwrap
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SECRET = 'sk-' + 'fake-not-a-real-key-0123456789'
MODEL = 'gpt-6.2-sol'
THREAD = '01a1a25a-0000-7000-8000-00000000000'

_FAKE_CLI = textwrap.dedent(r'''
    import json, os, sys, time
    from pathlib import Path

    root = Path(os.environ['FAKE_CODEX_ROOT'])
    argv = sys.argv[1:]
    if '--version' in argv:         # the runtime's own check, not a run
        print('codex-cli 0.180.0')
        sys.exit(0)
    prompt = sys.stdin.read()
    n = len(list(root.glob('call-*.json')))
    (root / f'call-{n}.json').write_text(json.dumps({
        'argv': argv, 'env': dict(os.environ), 'prompt': prompt, 'pid': os.getpid()}))
    plan = json.loads((root / 'plan.json').read_text())
    steps = plan[min(n, len(plan) - 1)]
    thread = f'__THREAD__{n + 1}'
    if 'resume' in argv:
        thread = argv[argv.index('resume') + 1]
    day = root / 'sessions' / '2026' / '12' / '25'
    day.mkdir(parents=True, exist_ok=True)
    found = list(day.glob(f'rollout-*-{thread}.jsonl'))
    rollout = found[0] if found else day / f'rollout-2026-12-25T00-00-0{n}-{thread}.jsonl'

    def write(kind, payload):
        with open(rollout, 'a') as fh:
            fh.write(json.dumps({'type': kind, 'payload': payload}) + '\n')

    def real(text):                 # TOKEN = what Codex was given, KEY = the key itself
        return (text.replace('TOKEN', os.environ.get('CODEX_API_KEY', 'none'))
                .replace('KEY', os.environ.get('FAKE_REAL_KEY', 'none')))

    def out(obj):
        print(json.dumps(obj), flush=True)

    def last_total():
        t = {'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0}
        if rollout.exists():
            for line in rollout.read_text().splitlines():
                p = json.loads(line)['payload']
                if p.get('type') == 'token_count' and p.get('info'):
                    t = p['info']['total_token_usage']
        return t

    if '--ephemeral' not in argv and not rollout.exists():
        write('session_meta', {'id': thread, 'cwd': os.getcwd(), 'originator': 'codex_exec'})
    for step in steps:
        (kind, value), = step.items()
        if kind == 'thread':
            out({'type': 'thread.started', 'thread_id': thread})
            out({'type': 'turn.started'})
        elif kind == 'say':
            out({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': value}})
        elif kind == 'tool':
            out({'type': 'item.started', 'item': {'type': 'command_execution', 'command': value}})
        elif kind == 'usage':
            last = dict(zip(('input_tokens', 'cached_input_tokens', 'output_tokens'), value))
            total = {k: v + last[k] for k, v in last_total().items()}
            write('event_msg', {'type': 'token_count', 'info': {
                'last_token_usage': last, 'total_token_usage': total}})
        elif kind == 'answer':      # one token_usage_record: [response id, tokens..., model?]
            rid, *nums = value
            write('token_usage_record', {
                'response_id': rid, 'model': nums[3] if len(nums) > 3 else '__MODEL__',
                'usage': dict(zip(('input_tokens', 'cached_input_tokens', 'output_tokens'),
                                  nums))})
        elif kind == 'rollout':
            write('event_msg', value)
        elif kind == 'raw_rollout':
            with open(rollout, 'a') as fh:
                fh.write(value + '\n')
        elif kind == 'out':
            out(value)
        elif kind == 'echo_key':
            print(real(value), flush=True)
        elif kind == 'err':
            print(real(value), file=sys.stderr, flush=True)
        elif kind == 'fail':
            write('event_msg', {'type': 'task_complete', 'completed_at': int(time.time()) + 1,
                                'error': value})
        elif kind == 'done':
            write('event_msg', {'type': 'task_complete', 'completed_at': int(time.time()) + 1})
            out({'type': 'turn.completed', 'usage': value or {}})
        elif kind == 'sleep':
            time.sleep(value)
        elif kind == 'exit':
            sys.exit(value)
''').replace('__THREAD__', THREAD).replace('__MODEL__', MODEL)

USAGE_LIMIT = {'message': "You've hit your usage limit. Try again later.",
               'codex_error_info': 'usage_limit_exceeded'}


def epoch(dt):
    return int(dt.timestamp())


def snapshot(weekly=100, short=10, *, allowed=None, week_in=timedelta(days=3), reached=None,
             credits=None):
    """An answer of `CodexRuntime.read_rate_limits`, weekly window second."""
    now = datetime.now(timezone.utc)
    limits = {
        'primary': {'used_percent': short, 'window_minutes': 300,
                    'resets_at': epoch(now + timedelta(hours=2))},
        'secondary': {'used_percent': weekly, 'window_minutes': 10080,
                      'resets_at': epoch(now + week_in)},
        'rate_limit_reached_type': reached}
    if credits is not None:
        limits['credits'] = credits
    out = {'rate_limits': limits}
    if allowed is not None:
        out['ordinary_usage_allowed'] = allowed
    return out


class World:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.data = tmp / 'data'
        self.fake = tmp / 'fake'
        self.project = tmp / 'project'
        for d in (self.data, self.fake / 'sessions', self.project):
            d.mkdir(parents=True)
        self.snapshot = None            # what the quota service answers; None = failed probe
        self.probes = 0
        self.secret = SECRET
        self.version = 'v1'
        self.vault_error = None
        self.opened = 0                 # how often the key itself was read
        self.notices = []
        self.logs = []
        self.offset = timedelta(0)
        self.runtime = None

    def now(self):
        return datetime.now(timezone.utc) + self.offset

    # setting up

    def enable(self, **change):
        from mc import codex_key_budget as budget
        return budget.save_settings(
            {'enabled': True, 'secret_name': 'openai-codex', **change}, confirmed=True)

    def exhaust(self, *, resets_in=timedelta(days=3), kind='usage_limit', status=None):
        """A refusal record, as a failed subscription run leaves it."""
        from mc import allowance_state as al
        al.record_exhaustion('codex', limit_kind=kind,
                             resets_at=(self.now() + resets_in).isoformat())
        if status:
            al._STATE['codex']['status'] = status
        return al.get('codex')

    def spend(self, usd):
        """Book `usd` in the current window, as a finished run would."""
        from mc import codex_key_budget as budget
        held = self.reserve()
        assert isinstance(held, budget.Reservation), held
        budget.attach(held.run_id, pid=1)
        budget.settle(held.run_id, usd, how='test')

    def reserve(self, **kw):
        from mc import codex_key_budget as budget
        args = {'session_id': 's', 'model': MODEL, 'secret_version': self.version, 'baseline': {},
                'resets_at': (self.now() + timedelta(days=3)).isoformat(), **kw}
        return budget.reserve(**args)

    def plan(self, *runs):
        (self.fake / 'plan.json').write_text(json.dumps(list(runs)))

    # looking

    def calls(self):
        return [json.loads(p.read_text()) for p in sorted(self.fake.glob('call-*.json'))]

    def ledger(self):
        return json.loads((self.data / 'codex_key_ledger.json').read_text())

    def spent(self):
        return (self.ledger()['window'] or {}).get('spent_usd')

    # running

    def session(self, **kw):
        return {'project_id': 'proj1', 'trigger_type': 'manual', **kw}

    def dispatch(self, session=None, model=MODEL, task='do it'):
        session = self.session() if session is None else session
        session.setdefault('agent_model', model)      # as _dispatch_via_runtime stamps it
        handle = self.runtime.dispatch(project_path=str(self.project), task=task, model=model,
                                       system_prompt='CTX', mc_session_id='mc-1',
                                       session_dict=session)
        return handle, session

    def run(self, session=None, **kw):
        handle, session = self.dispatch(session, **kw)
        self.wait(session)
        return handle, session

    def wait(self, session, timeout=8.0):
        from mc import codex_key_billing as billing
        end = time.time() + timeout
        while time.time() < end:
            if session.get('process_alive') is False:
                for r in list(billing._runs.values()):
                    assert r.settled.wait(10), 'the run was never settled'
                return
            time.sleep(0.02)
        raise AssertionError(f"the run never ended: {session.get('log_lines')}")


def text_of(session):
    return '\n'.join(str(x) for x in session.get('log_lines') or [])


@pytest.fixture
def world(tmp_path, monkeypatch):
    import mc.agent_runtime as ar
    from mc import allowance_state as al
    from mc import codex_key_billing as billing
    from mc import codex_key_budget as budget
    from mc import codex_key_meter as meter
    from mc import codex_key_relay as relay

    w = World(tmp_path)
    monkeypatch.setattr(relay, '_server', None)
    monkeypatch.setattr(relay, '_lanes', {})
    monkeypatch.setattr(relay, 'UPSTREAM', 'http://127.0.0.1:9/nowhere')
    monkeypatch.setattr(budget, '_data_dir', w.data)
    monkeypatch.setattr(budget, '_wired', True)
    monkeypatch.setattr(budget, '_notifier', lambda t, b: w.notices.append((t, b)))
    monkeypatch.setattr(budget, '_now_fn', w.now)
    monkeypatch.setattr(meter, 'POLL_S', 0.05)
    monkeypatch.setattr(meter, 'FINAL_READ_S', 0.3)
    for mod in (budget, meter, billing, relay):
        monkeypatch.setattr(mod, '_log', lambda *a, **k: w.logs.append(' '.join(map(str, a))))

    monkeypatch.setattr(al, 'STATE_PATH', tmp_path / 'allowance.json')
    monkeypatch.setattr(al, '_STATE', {})
    monkeypatch.setattr(al, '_LAST_PROBE', {})
    monkeypatch.setattr(billing, '_reading', None)
    monkeypatch.setattr(billing, '_probe_failed_at', None)
    monkeypatch.setattr(billing, '_runs', {})

    def value(name, project_id, unattended):
        w.opened += 1
        if w.vault_error:
            raise w.vault_error
        return w.secret

    def version(name):
        if w.vault_error:
            raise w.vault_error
        return w.version
    monkeypatch.setattr(billing, '_secret_value', value)
    monkeypatch.setattr(billing, '_secret_version', version)
    monkeypatch.setattr(billing, '_secret_opens', lambda name: not w.vault_error)

    # The walk up from the project folder must not reach this machine's own
    # ~/.codex/config.toml: pytest's temp folder is inside the home folder.
    paths = billing._config_paths
    monkeypatch.setattr(billing, '_config_paths', lambda cwd, env: [
        p for p in paths(cwd, env) if p.is_relative_to(tmp_path)])
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex_home'))
    for name in ('CODEX_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('FAKE_CODEX_ROOT', str(w.fake))
    monkeypatch.setattr(ar, '_CODEX_HOME', w.fake / 'sessions')
    script = tmp_path / 'fake_codex.py'
    script.write_text(_FAKE_CLI)

    def read_rate_limits(self):
        w.probes += 1
        return w.snapshot
    monkeypatch.setattr(ar.CodexRuntime, 'read_rate_limits', read_rate_limits)
    monkeypatch.setattr(ar.CodexRuntime, '_cmd_prefix', lambda self: [sys.executable, str(script)])
    w.runtime = ar.CodexRuntime()
    yield w
    for r in list(billing._runs.values()):
        if r.pid is not None and not r.settled.is_set():
            r.stop('test over')
            r.settled.wait(5)
    if relay._server is not None:
        relay._server.shutdown()
        relay._server.server_close()
