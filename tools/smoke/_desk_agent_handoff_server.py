"""Real chat, dispatch-tool and launch routes for the storyboard hand-off smoke.

Temporary store; no live Desk data. Only two things are fake: the model CLI process
(it uses the dispatch tool whenever it is given one) and the launch of the child.
"""
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flask import Flask, jsonify, request
from werkzeug.serving import make_server
from mc import claude_cli_min_version, desk, desk_dispatch, desk_research as research, desk_story
from mc.blueprints import agent_routes, desk_agent_chat_routes, desk_routes

logging.getLogger('werkzeug').setLevel(logging.ERROR)
PROJECT = {'id': 'clayrune', 'name': 'Clayrune',
           'roster': [{'character': 'global:dave'}, {'character': 'global:posy'}]}
CHARS = {name: {'name': name, 'agent_name': name.title(), 'body': 'Help with the Desk.', 'engine': {}}
         for name in ('dave', 'posy')}
launched: list[str] = []

with tempfile.TemporaryDirectory(prefix='desk-handoff-') as directory:
    sandbox = Path(directory)
    desk_routes.wire(load_projects_fn=lambda: [PROJECT],
                     load_project_fn=lambda pid: PROJECT if pid == PROJECT['id'] else None,
                     store_path=sandbox / 'desk.json', signals_path=sandbox / 'signals.jsonl', uploads_root=sandbox)
    desk.upsert_presence('clayrune', {'desk_agent': 'global:dave'})
    desk_story._chars.read_character = lambda _scope, name, **_k: CHARS.get(name)
    desk_story._resolve_engine = lambda *a: SimpleNamespace(provider='claude', model='pinned')
    desk_story._call_model = lambda provider, **kw: research.run(provider, **kw)
    research._claude_guard_supported = lambda *a: True
    claude_cli_min_version.installed_version = lambda *a, **k: '2.1.337 (Claude Code)'
    research._register = lambda *a: None
    research.capability = lambda *a: {'toolless': False, 'label': 'test'}
    agent_routes.DATA_DIR = sandbox
    agent_routes._engine_pace_dispatch.prepare = lambda pid, ref, **kw: (ref, {})

    def launch(pid, task, resume='', **kw):
        launched.append(task)
        return f'child-{len(launched)}'
    agent_routes._dispatch_agent_internal = launch

    app = Flask(__name__)
    for blueprint in (desk_routes.bp, desk_agent_chat_routes.bp, agent_routes.bp):
        app.register_blueprint(blueprint)

    class Cli:
        pid, returncode = 345, 0

        def __init__(self, cmd, **kw):
            self.env = kw['env']

        def communicate(self, body=None, timeout=None):
            tools, servers = list(research.TOOLS[:2]), []
            token = self.env.get('CLAYRUNE_DESK_TURN')
            reply = 'Nothing could be handed on.'
            if token:
                urlopen(Request(f'http://127.0.0.1:{os.environ["MC_PORT"]}/api/desk/dispatch-tool', method='POST',
                                data=json.dumps({'agent': 'global:posy', 'task': 'Build the HTML page'}).encode(),
                                headers={'Content-Type': 'application/json', 'X-Desk-Turn': token}), timeout=30)
                tools.append(desk_dispatch.TOOL)
                servers = [{'name': 'desk', 'status': 'connected'}]
                reply = 'I handed the page to a builder.'
            return '\n'.join(json.dumps(e) for e in [
                {'type': 'system', 'subtype': 'init', 'tools': tools, 'mcp_servers': servers},
                {'type': 'result', 'result': json.dumps({'reply': reply})}]), ''

    research.subprocess.Popen = Cli

    @app.get('/__launched')
    def launched_children():
        return jsonify({'launched': [f'child-{n}' for n in range(1, len(launched) + 1)]})

    @app.post('/__finish')
    def finish():
        """The named child (default: the newest) reports back, through the sink it was launched with."""
        child = (request.get_json(silent=True) or {}).get('child') or f'child-{len(launched)}'
        with desk._store_lock:
            sessions = desk._read_store()['agent_threads']['clayrune']['global:dave']['dispatch_sessions']
        desk_dispatch.deliver({'parent_session_id': sessions[child]['sink'], 'project_id': 'clayrune',
                               'event_id': f'{child}:turn:1'},
                              {'status': 'completed', 'summary': 'The page is built.', 'who': 'Posy'})
        return jsonify({'child': child, 'launched': len(launched)})

    @app.post('/__shutdown')
    def shutdown():
        threading.Thread(target=server.shutdown).start()
        return jsonify({'ok': True})

    server = make_server('127.0.0.1', 0, app, threaded=True)
    os.environ['MC_PORT'] = str(server.server_port)
    print(json.dumps({'port': server.server_port}), flush=True)
    server.serve_forever()
