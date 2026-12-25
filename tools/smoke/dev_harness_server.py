"""Disposable backend for tools/smoke/dev-harness.mjs.

The real harness routes, activation gate, native runner and managed merge-back,
on throwaway repositories under a temporary folder. Replaced: who is calling,
the passcode check, the chat session, the job runner (a thread here) and the
one network download. Nothing here reads or writes the real install.

Prints one JSON line with the port, then serves until its stdin closes.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

BASE = Path(tempfile.mkdtemp(prefix='dh-smoke-'))
os.environ['MC_DATA_DIR'] = str(BASE / 'install')
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flask import Flask, jsonify, request  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from mc import agent_worktree, caller_attribution, skills  # noqa: E402
from mc import dev_harness_dispatch, dev_harness_landing, dev_harness_sources  # noqa: E402
from mc.blueprints import agent_routes, dev_harness_routes, local_auth  # noqa: E402
from mc.dev_harness_catalogue import load_catalogue  # noqa: E402
from mc.dev_harness_policy import resolve_policy  # noqa: E402

PASSCODE = 'fixture-passcode'
CHAT = 'smoke-chat'


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(['git', *args], cwd=repo, capture_output=True,
                          stdin=subprocess.DEVNULL, check=True)
    return done.stdout.decode('utf-8').strip()


def make_repo(name: str) -> dict:
    root = BASE / name
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'config', 'user.name', 'Fixture')
    git(root, 'config', 'user.email', 'fixture@localhost')
    git(root, 'config', 'core.autocrlf', 'false')
    (root / '.gitignore').write_text('.clayrune/\n__pycache__/\n', encoding='utf-8')
    (root / 'app.py').write_text('value = 1\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text('[tool.fixture]\n', encoding='utf-8')
    git(root, 'add', '.gitignore', 'app.py', 'pyproject.toml')
    git(root, 'commit', '-qm', 'baseline')
    # The stand-in checker: it fails when the code it is run against says BROKEN.
    tool = root / '.clayrune' / 'checker.py'
    tool.parent.mkdir()
    tool.write_text(
        'import pathlib, sys\n'
        'if "--version" in sys.argv: print("pytest 8.4.2")\n'
        'elif "BROKEN" in pathlib.Path("app.py").read_text(): raise SystemExit(1)\n',
        encoding='utf-8')
    return {'id': name, 'name': name, 'project_path': str(root)}


PROJECTS = {name: make_repo(name) for name in ('harness-a', 'harness-b')}
PROJECTS['harness-empty'] = {'id': 'harness-empty', 'name': 'harness-empty', 'project_path': ''}


def commands(project_id: str) -> str:
    tool = str(Path(PROJECTS[project_id]['project_path']) / '.clayrune' / 'checker.py')
    return json.dumps({
        'native_checks': {'unit': {'enabled': True, 'severity': 'required', 'practice_ids': ['P02']}},
        'steps': [{'id': 'unit', 'recipe_id': 'pytest', 'launcher': [sys.executable, tool],
                   'targets': [], 'configs': ['pyproject.toml'], 'tool_roots': [tool],
                   'command_args': ['tests'], 'coverage': None, 'timeout_seconds': 60}],
        'groups': [{'id': 'all', 'include': ['*'], 'check_ids': ['unit'],
                    'not_applicable_check_ids': [], 'reason_code': 'source_change'}]}, indent=2)


def stage_guidance() -> str:
    """Stands in for the Git import: the download is the only thing not real."""
    catalogue = load_catalogue()
    selected = dev_harness_sources.selected_sources(
        resolve_policy({'profile': 'local-hobby'}, catalogue), catalogue)
    staging_id = 'feedface0001'
    root = skills.STAGING_SKILLS_DIR / staging_id
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    (root / 'LICENSE').write_text('MIT fixture licence\n', encoding='utf-8')
    for source in selected:
        path = root / source['subpath'] / 'SKILL.md'
        path.parent.mkdir(parents=True)
        path.write_text('Fixture guidance\n', encoding='utf-8')
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in root.rglob('*') if p.is_file()}
    (root / '.mc_git_source.json').write_text(json.dumps({
        'clone_url': dev_harness_sources.ORIGIN, 'commit': dev_harness_sources.PIN,
        'subpath': None, 'files': files}), encoding='utf-8')
    return staging_id


def install_job(command: str) -> None:
    plan = command.rsplit("'--plan' '", 1)[-1].rstrip("'") if os.name == 'nt' else command.split()[-1]
    project_id = command.split("'--project-id' '")[1].split("'")[0] if os.name == 'nt' \
        else command.split('--project-id ')[1].split()[0]
    dev_harness_sources.execute_install(STORE, project_id, plan)


def start_job(project_id, session_id, job_data=None, completion_hook=None, caller=None):
    command = job_data['command']

    def work():
        time.sleep(0.6)  # long enough for the panel to show Running
        if 'mc.dev_harness_sources' in command:
            install_job(command)
        else:
            run_id = command.split()[-1].strip("'")
            dev_harness_dispatch.run_request(STORE, project_id, run_id,
                                             register=lambda *a: None, unregister=lambda p: None)
        if completion_hook:
            completion_hook({'status': 'done'})

    threading.Thread(target=work, daemon=True).start()
    return jsonify({'job_id': 'fixture-job'})


skills.STAGING_SKILLS_DIR = BASE / 'staging'
caller_attribution.attribute_caller = lambda *a: caller_attribution.Attribution(caller_attribution.UNATTRIBUTED)
local_auth._local_auth_is_configured = lambda: True
local_auth._local_auth_try_passcode = lambda value: value == PASSCODE
agent_routes.get_manager = lambda _: SimpleNamespace(lock=threading.RLock())
agent_routes.agent_job_start = start_job
agent_routes._job_on_complete = lambda result: None
agent_routes._register_process = lambda *a: None
agent_routes._unregister_process = lambda *a: None
for pid in PROJECTS:
    agent_routes.agent_sessions[f'{CHAT}-{pid}'] = {
        'session_id': f'{CHAT}-{pid}', 'project_id': pid, 'task': f'Chat in {pid}',
        'started_at': '2026-01-01T00:00:00Z'}

dev_harness_routes.wire(data_root=BASE / 'install' / 'data', load_project_fn=PROJECTS.get)
assert dev_harness_routes._store is not None
STORE = dev_harness_routes._store
dev_harness_landing.store_for_landing = lambda: STORE

app = Flask(__name__)
app.register_blueprint(dev_harness_routes.bp)


@app.post('/api/skills/import/git')
def import_git():
    data = request.get_json()
    if data.get('passcode') != PASSCODE:
        return jsonify({'error': 'bad_passcode'}), 403
    if data.get('ref') != dev_harness_sources.PIN or data.get('auto_install') is not False:
        return jsonify({'error': 'unexpected import request'}), 400
    return jsonify({'staging_id': stage_guidance()})


@app.post('/_fixture/land')
def land():
    """A finished agent change going through the real managed merge-back."""
    data = request.get_json()
    project = PROJECTS[data['project_id']]
    name = f"change-{data['change']}"
    ok, path = agent_worktree.create(project, name)
    if not ok:
        return jsonify({'error': path}), 500
    text = 'value = "BROKEN"\n' if data['change'] == 'bad' else 'value = 2\n'
    (Path(path) / 'app.py').write_text(text, encoding='utf-8')
    git(Path(path), 'commit', '-qam', name)
    status, detail = agent_worktree.merge_back(project, name)
    return jsonify({'status': status, 'detail': detail,
                    'master': (Path(project['project_path']) / 'app.py').read_text(encoding='utf-8')})


if __name__ == '__main__':
    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({'port': server.server_port, 'passcode': PASSCODE,
                      'projects': list(PROJECTS.values()),
                      'commands': {p: commands(p) for p in ('harness-a', 'harness-b')}}), flush=True)
    try:
        sys.stdin.read()  # the smoke closes our stdin when it is done
    finally:
        server.shutdown()
        shutil.rmtree(BASE, ignore_errors=True)
