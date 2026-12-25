"""Ephemeral REAL Flask/filesystem backend for the MC-1151 P4b Agent listings smoke.

The Desk store, the agent-listing store, the lint and export gate, the routes and
both human gates (with a passcode) are the production code, writing only inside a
TemporaryDirectory. Never imports server.py; never reads the operator's Desk store,
vault, config or browser profiles; never opens a network socket but the loopback page.

  GET /__files     hash of every file outside the agent-listing folder
  GET /__bump      one more owner excerpt, written behind the page's back (a stale edit)
  GET /__shutdown
"""
import hashlib
import json
import logging
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flask import Flask, jsonify, send_file
from werkzeug.serving import make_server

from mc import desk, state
from mc.blueprints import desk_agent_routes, desk_routes, local_auth

logging.getLogger('werkzeug').setLevel(logging.ERROR)
PASSCODE = 'open-sesame-1151'
PID, CID = 'alpha', 'camp-al'
PROJECT = {'id': PID, 'name': 'Listing test', 'status': 'active', 'domain': 'general',
           'emoji': '', 'description': '', 'summary': '', 'current_task': 'Idle', 'next_action': '',
           'blocked': False, 'activity_log': [], 'backlog': [], 'project_path': '/isolated',
           'last_updated': '2026-10-23T00:00:00Z', 'last_updated_relative': 'today',
           'live_agent': None, 'display_order': 0, 'provider': 'claude', 'roster': []}

with tempfile.TemporaryDirectory(prefix='mc1151-p4b-') as directory:
    sandbox = Path(directory)
    (sandbox / 'uploads').mkdir()
    (sandbox / 'data' / 'projects').mkdir(parents=True)
    state.CONFIG = {'desk_v1': True, 'desk_v1_live': True}
    local_auth.LOCAL_AUTH_PATH = sandbox / 'local_auth.json'
    local_auth._local_auth_set_passcode(PASSCODE)
    desk_routes.wire(load_projects_fn=lambda: [PROJECT],
                     load_project_fn=lambda pid: PROJECT if pid == PID else None,
                     store_path=sandbox / 'data' / 'desk.json',
                     signals_path=sandbox / 'signals.jsonl', uploads_root=sandbox / 'uploads')
    desk.create_campaign('Launch Atlas', 'Search issues from an agent', campaign_id=CID,
                         project_id=PID, state='draft',
                         plan={'title': 'Launch Atlas', 'accounts': [{'id': 'ch-x', 'platform': 'x'}],
                               'end': {}, 'cadence': {}})
    desk.upsert_presence(PID, {'accounts': [
        {'channel_id': 'ch-x', 'platform': 'x', 'identity': '@clay'}]})
    desk_agent_routes.wire(base_dir=sandbox, projects_dir=sandbox / 'data' / 'projects')

    app = Flask(__name__, static_folder=str(ROOT / 'static'))
    for blueprint in (desk_routes.bp, desk_agent_routes.bp, local_auth.bp):
        app.register_blueprint(blueprint)

    @app.get('/')
    def index(): return send_file(ROOT / 'static/index.html')

    @app.get('/api/projects')
    def projects(): return jsonify([PROJECT])

    @app.get('/api/config')
    def config(): return jsonify({'desk_v1': True, 'desk_v1_live': True, 'user_timezone': 'UTC'})

    @app.get('/api/characters')
    def characters(): return jsonify([])

    @app.get('/api/floor')
    def floor(): return jsonify({'bench': []})

    @app.get('/__files')
    def files():
        own = sandbox / 'data' / 'desk_agent'
        return jsonify({p.relative_to(sandbox).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(sandbox.rglob('*'))
                        if p.is_file() and own not in p.parents and p.name != 'local_auth.json'
                        and p.suffix != '.lock'})

    @app.get('/__bump')
    def bump():
        store = desk_agent_routes._s()
        doc = store.get_checklist(PID, CID)
        assert doc is not None
        store.add_evidence(PID, CID, doc['checklist']['revision'], {
            'excerpt': 'Added from another window.', 'source_url': 'https://atlas.example.com/other',
            'source_kind': 'owner_provided', 'field_bindings': ['description']})
        doc = store.get_checklist(PID, CID)
        assert doc is not None
        return jsonify({'revision': doc['checklist']['revision']})

    @app.get('/__shutdown')
    def shutdown():
        server.shutdown()
        return jsonify({'ok': True})

    @app.get('/assets/<path:name>')
    def assets(name): return send_file(ROOT / 'assets' / name)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    print(json.dumps({'port': server.server_port}), flush=True)
    server.serve_forever()
