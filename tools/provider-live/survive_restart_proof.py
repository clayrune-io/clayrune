"""MC-1150: one Claude Mode B turn survives a hard server restart, end to end.

Starts a disposable second Clayrune (this checkout's server.py) on its own
port, with a temp HOME, MC_DATA_DIR and temp dir, and
agent_survive_restart_enabled on in that copy only. Dispatches one turn that
sleeps in a Bash call, kills that server in the middle, starts another on the
same data, and checks the reply arrives once in the same chat. It talks to
the Clayrune that launched it only to register its own server pids.

    survive_restart_proof.py <run-label> [--stub] [--no-restart]

--stub        the real `claude` CLI talks to messages_api_stub.py instead of
              Anthropic: the model's two answers are scripted, everything else
              (server, shim, CLI, Bash tool) is real. Spends nothing.
(no --stub)   a real haiku turn; needs ANTHROPIC_API_KEY in the environment
              (tools/with-secret.py --env ANTHROPIC_API_KEY=<vault name> -- ...).
--no-restart  control run: same turn, no kill.

Writes the record, both server logs and the chat text to _scratch/live/<label>/.
"""
import json, os, re, shutil, socket, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path

import psutil

REPO = Path(__file__).resolve().parent.parent.parent
PY = sys.executable       # run this with the interpreter the server should use
PORT = 5437
LABEL = sys.argv[1]
RESTART = '--no-restart' not in sys.argv
OUT = REPO / '_scratch' / 'live' / LABEL
OUT.mkdir(parents=True, exist_ok=True)
T0 = time.time()
REC = {'label': LABEL, 'port': PORT, 'restart': RESTART, 'events': []}


def ev(msg, **kw):
    row = {'t': round(time.time() - T0, 1), 'wall': time.strftime('%H:%M:%S'), 'msg': msg, **kw}
    REC['events'].append(row)
    print(f"[{row['t']:6.1f}s {row['wall']}] {msg} {json.dumps(kw) if kw else ''}", flush=True)


def req(method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    base = f'http://127.0.0.1:{PORT}'
    r = urllib.request.Request(base + path, data=data, method=method,
                               headers={'Content-Type': 'application/json', 'Origin': base})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            code, raw = resp.status, resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read().decode('utf-8', 'replace')
    try:
        return code, json.loads(raw) if raw else {}
    except ValueError:
        return code, {'_raw': raw[:500]}


def listening():
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(('127.0.0.1', PORT)) == 0


def port_free():
    with socket.socket() as s:
        try:
            s.bind(('127.0.0.1', PORT))
        except OSError:
            return False
    return True


home = Path(tempfile.mkdtemp(prefix='mc1150-live-'))
data = home / 'mc-data'
proj = home / 'proj'
tmp = home / 'tmp'
data.mkdir(); proj.mkdir(); tmp.mkdir()
# the boot-time `pip install` runs when there is no stamp; copy the stamps so the shared venv is left alone
real = Path(os.environ.get('USERPROFILE') or Path.home()) / '.clayrune'
for dst in (home / '.clayrune', data / '.clayrune'):
    dst.mkdir(parents=True, exist_ok=True)
    for name in ('requirements_installed.sha256', 'requirements_passkeys_installed.sha256'):
        if (real / name).is_file():
            shutil.copyfile(real / name, dst / name)
(data / 'config.json').write_text(json.dumps({
    'agent_survive_restart_enabled': True,     # this copy only
    'process_sweep_enabled': False,            # never sweep the box's other CLIs
    'scribe_enabled': False, 'auto_model_enabled': False,
}), encoding='utf-8')
REC['home'] = '<temp home>'

env = {k: v for k, v in os.environ.items()
       if not k.startswith(('CLAUDE_', 'CLAUDECODE', 'CLAYRUNE_', 'MC_'))}
env.update({'MC_REMOTE_ENABLED': '0', 'MC_BIND_LOOPBACK': '1', 'MC_PORT': str(PORT),
            'MC_DATA_DIR': str(data), 'USERPROFILE': str(home), 'HOME': str(home),
            'PYTHONIOENCODING': 'utf-8',
            # own temp dir: the boot tmp-sweep deletes clayrune-sysprompt-*.txt older than a day from gettempdir()
            'TEMP': str(tmp), 'TMP': str(tmp)})
STUB = '--stub' in sys.argv     # model scripted by a local stand-in for the Messages API; nothing is spent
stub_log = None
if STUB:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import messages_api_stub
    _srv, _sport = messages_api_stub.start()
    stub_log = messages_api_stub.LOG
    env['ANTHROPIC_BASE_URL'] = f'http://127.0.0.1:{_sport}'
    env['ANTHROPIC_API_KEY'] = 'stub-not-a-key'
    for k in ('ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'):
        env.pop(k, None)
REC['model'] = 'scripted local stub' if STUB else 'real (haiku)'
if not env.get('ANTHROPIC_API_KEY'):
    sys.exit('ANTHROPIC_API_KEY not in the environment (run through tools/with-secret.py)')

servers = []   # Popen handles this script started


def start_server(tag):
    if not port_free():
        sys.exit(f'port {PORT} is not free; refusing')
    log = open(OUT / f'server-{tag}.log', 'ab')
    p = subprocess.Popen([PY, 'server.py'], cwd=str(REPO), env=env, stdout=log, stderr=log)
    servers.append(p)
    try:
        # Register with the Clayrune that launched this script, when there is one.
        owner_pid, owner_port = os.environ.get('CLAYRUNE_PROJECT_ID'), os.environ.get('CLAYRUNE_PORT')
        if owner_pid and owner_port:
            body = json.dumps({'pid': p.pid, 'name': f'MC-1150 live proof server {tag} :{PORT}',
                               'project_id': owner_pid,
                               'command': 'python server.py (disposable, own port and data dir)'}).encode()
            urllib.request.urlopen(urllib.request.Request(
                f'http://localhost:{owner_port}/api/processes/register', data=body, method='POST',
                headers={'Content-Type': 'application/json'}), timeout=5).read()
    except Exception as e:
        ev('process registration failed', error=str(e))
    deadline = time.time() + 120
    while time.time() < deadline:
        if p.poll() is not None:
            sys.exit(f'server {tag} exited early rc={p.returncode}; see {OUT}')
        if listening():
            ev(f'server {tag} listening', pid=p.pid)
            return p
        time.sleep(0.5)
    sys.exit(f'server {tag} never listened')


def session(sid):
    code, r = req('GET', '/api/project/livepass/agent/status')
    rows = (r.get('sessions') if isinstance(r, dict) else r) or []
    for s in rows:
        if s.get('session_id') == sid:
            return s
    return None


def alive(pid):
    try:
        return bool(pid) and psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def shim_files(sid):
    d = data / 'data' / 'agent_shims' / sid
    out = {}
    for name in ('shim.json', 'checkpoint.json', 'exit.json', 'spec.json'):
        f = d / name
        if f.exists():
            try:
                out[name] = json.loads(f.read_text(encoding='utf-8'))
            except Exception as e:
                out[name] = {'_unreadable': str(e)}
            out[name + ':mtime'] = f.stat().st_mtime
    return out


sid = ''
pids = {}
try:
    a = start_server('A')
    code, r = req('GET', '/api/config')
    ev('flag in the test copy', agent_survive_restart_enabled=(r or {}).get('agent_survive_restart_enabled'),
       process_sweep_enabled=(r or {}).get('process_sweep_enabled'))
    code, r = req('GET', '/api/agent/providers?refresh=1', timeout=90)
    pr = [p for p in (r.get('providers') or []) if p.get('name') == 'claude']
    ev('claude provider', installed=pr and pr[0].get('installed'), auth=pr and pr[0].get('auth_status'),
       version=pr and pr[0].get('version'))
    code, r = req('POST', '/api/project/livepass',
                  {'name': 'Live pass', 'project_path': str(proj), 'provider': 'claude'})
    if code >= 300:
        sys.exit(f'project create failed {code} {r}')
    A, B = f'PROOF{os.getpid()}', f'X{int(time.time()) % 100000}'
    marker = A + B
    task = (f'Use the Bash tool to run exactly this command: sleep 45\n'
            f'When it has finished, reply with exactly one line: the two strings {A} and {B} '
            f'joined with no space or punctuation. Run no other tool.')
    code, r = req('POST', '/api/project/livepass/agent/dispatch',
                  {'task': task, 'provider': 'claude', 'model': 'haiku', 'source': 'ui'})
    if code != 200 or not r.get('session_id'):
        sys.exit(f'dispatch failed {code} {r}')
    sid = r['session_id']
    ev('dispatched', session_id=sid, marker=marker)

    # wait for the Bash tool call to show in the chat
    deadline = time.time() + 120
    tool_seen = 0.0
    while time.time() < deadline:
        s = session(sid) or {}
        lines = s.get('log_lines') or []
        if any('sleep 45' in l and not l.lstrip().startswith('>') and 'Use the Bash' not in l for l in lines):
            tool_seen = time.time()
            ev('tool call visible in the chat', status=s.get('status'), lines=len(lines))
            break
        if s.get('status') not in (None, 'running', 'starting'):
            (OUT / 'early.json').write_text(json.dumps(s, indent=1, default=str), encoding='utf-8')
            sys.exit(f"turn ended before the tool call: status={s.get('status')}; see early.json")
        time.sleep(1)
    if not tool_seen:
        sys.exit('tool call never showed')

    if RESTART:
        # a checkpoint written after the tool call was read
        deadline = time.time() + 30
        while time.time() < deadline:
            f = shim_files(sid)
            if f.get('checkpoint.json:mtime', 0) >= tool_seen:
                break
            time.sleep(0.5)
        f = shim_files(sid)
        man = f.get('shim.json') or {}
        pids = {'server_a': a.pid, 'shim': man.get('shim_pid'), 'cli': man.get('cli_pid')}
        ck = f.get('checkpoint.json') or {}
        ev('before the kill', pids=pids, checkpoint_age_s=round(time.time() - f.get('checkpoint.json:mtime', 0), 1),
           checkpoint_keys=sorted(ck.keys())[:20], shim_alive=alive(pids['shim']), cli_alive=alive(pids['cli']))
        before = session(sid) or {}
        (OUT / 'before_kill.json').write_text(json.dumps(before, indent=1, default=str), encoding='utf-8')
        a.kill()                       # TerminateProcess on the one pid this script started
        a.wait(timeout=20)
        ev('server A killed', rc=a.returncode)
        deadline = time.time() + 30
        while not port_free() and time.time() < deadline:
            time.sleep(0.5)
        ev('after the kill', port_free=port_free(), shim_alive=alive(pids['shim']), cli_alive=alive(pids['cli']))
        if not (alive(pids['shim']) and alive(pids['cli'])):
            sys.exit('the shim or the CLI died with the server; nothing to adopt')
        b = start_server('B')
        pids['server_b'] = b.pid
        s = session(sid) or {}
        ev('first status from server B', present=bool(s), status=s.get('status'),
           lines=len(s.get('log_lines') or []), cli_alive=alive(pids['cli']))

    # wait for the turn to finish
    deadline = time.time() + 240
    final = {}
    while time.time() < deadline:
        final = session(sid) or {}
        if final and final.get('status') not in ('running', 'starting'):
            break
        time.sleep(1)
    lines = final.get('log_lines') or []
    reply_lines = [l for l in lines if marker in l and not l.lstrip().startswith('>')]
    ev('turn finished', status=final.get('status'), lines=len(lines), marker_count=len(reply_lines),
       cost_usd=final.get('cost_usd'), num_turns=final.get('num_turns'),
       claude_session_id=final.get('claude_session_id'))
    time.sleep(8)                      # anything owed a second time would land here
    again = session(sid) or {}
    lines2 = again.get('log_lines') or []
    reply2 = [l for l in lines2 if marker in l and not l.lstrip().startswith('>')]
    ev('8 s later', status=again.get('status'), lines=len(lines2), marker_count=len(reply2),
       cost_usd=again.get('cost_usd'))
    (OUT / 'final.json').write_text(json.dumps(again, indent=1, default=str), encoding='utf-8')
    (OUT / 'chat.txt').write_text('\n'.join(str(l).rstrip('\n') for l in lines2), encoding='utf-8')
    code, conv = req('GET', '/api/project/livepass/conversations')
    (OUT / 'conversations.json').write_text(json.dumps(conv, indent=1, default=str)[:200000], encoding='utf-8')
    sdir = data / 'data' / 'agent_shims' / sid
    if sdir.is_dir():
        REC['shim_dir_files'] = sorted(p.name for p in sdir.iterdir())
        for p in sdir.iterdir():
            if p.suffix in ('.json', '.jsonl') and p.stat().st_size < 400000 and 'spec' not in p.name:
                shutil.copyfile(p, OUT / ('shim_' + p.name))
    REC['verdict'] = {
        'same_session_present': bool(again), 'status': again.get('status'),
        'reply_once': len(reply2) == 1, 'marker_count': len(reply2),
    }
    ev('VERDICT', **REC['verdict'])
finally:
    # stop the chat through the product, then stop the server this script started
    try:
        if sid and listening():
            code, r = req('POST', '/api/project/livepass/agent/stop', {'session_id': sid})
            ev('agent stop', code=code)
            time.sleep(4)
    except Exception as e:
        ev('agent stop failed', error=str(e))
    if sid and not pids:
        man = shim_files(sid).get('shim.json') or {}
        pids = {'shim': man.get('shim_pid'), 'cli': man.get('cli_pid')}
    for p in servers:
        if p.poll() is None:
            p.kill()
            try:
                p.wait(timeout=20)
            except Exception:
                pass
    time.sleep(2)
    left = {k: v for k, v in pids.items() if k in ('shim', 'cli') and alive(v)}
    for k, v in left.items():          # children of the servers this script started, by recorded pid
        try:
            psutil.Process(v).kill()
        except psutil.Error:
            pass
    time.sleep(1)
    ev('cleanup', leftover_before_kill=left,
       still_alive={k: v for k, v in pids.items() if k in ('shim', 'cli') and alive(v)},
       port_free=port_free())
    if stub_log is not None:
        REC['stub_requests'] = [{k: v for k, v in r.items() if k != 't'} | {'at': round(r['t'] - T0, 1)} for r in stub_log]
        ev('stub requests', n=len(stub_log), answers=[r.get('answer') for r in stub_log if r.get('answer')])
    (OUT / 'record.json').write_text(json.dumps(REC, indent=1, default=str), encoding='utf-8')
    shutil.rmtree(home, ignore_errors=True)
