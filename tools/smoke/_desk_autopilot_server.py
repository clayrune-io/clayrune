"""Real Flask/store fixture for desk-v1-live-autopilot.mjs.

The Desk routes, the Autopilot routes and the store are the real ones; only the
edges are replaced, all inside a TemporaryDirectory: the credential vault (an X
token that exists), the platform transport (nothing is ever sent, and the tick
never runs), and the dashboard passcode (`smoke-pass`, checked by the real
`_require_human_passcode` through the real local_auth hooks). Never imports
server.py or reads the operator's Desk store, accounts, vault or config.
"""
import json
import logging
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flask import Flask, jsonify, send_file
from werkzeug.serving import make_server
from mc import desk, desk_accounts, desk_pieces as pieces, desk_publish, secrets_store
from mc.blueprints import desk_agent_chat_routes, desk_routes, local_auth

logging.getLogger('werkzeug').setLevel(logging.ERROR)
PASSCODE = 'smoke-pass'
CID = 'camp-live'
LEGACY = 'camp-legacy'
PROJECTS = [dict(id='alpha', name='Alpha', status='active', domain='general', description='', summary='',
                 current_task='Idle', activity_log=[], backlog=[], project_path='/isolated', roster=[],
                 live_agent=None)]
CHARACTERS = [{'ref': 'global:writer', 'scope': 'global', 'name': 'writer', 'agent_name': 'Posy', 'display_name': 'Posy'}]


def at(days, hour=10):
    day = (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return day.isoformat()


with tempfile.TemporaryDirectory(prefix='autopilot-live-') as directory:
    sandbox = Path(directory)
    uploads = sandbox / 'uploads'
    uploads.mkdir()

    # The vault: one X token that exists, and nothing else.
    entry = {'name': 'x.oauth-token', 'allow_unattended': True}
    secrets_store.list_secrets = lambda *a, **k: [entry]
    secrets_store.is_locked = lambda: False
    secrets_store.is_readable = lambda name: name == entry['name']
    secrets_store.get_secret_value = lambda name, **k: 'tok-' + name
    # Nothing reaches a platform.
    def no_network(*a, **k):
        raise AssertionError('the smoke reached a platform')
    desk_publish.RECEIPTS_PATH = sandbox / 'desk_receipts.json'
    desk_publish._post_tweet = no_network
    desk_publish._post_linkedin = no_network
    desk_publish._get_tweet = no_network
    # The real passcode check, with a passcode set for this process only.
    local_auth._local_auth_is_configured = lambda: True
    local_auth._local_auth_try_passcode = lambda code: code == PASSCODE

    desk_routes.wire(load_projects_fn=lambda: PROJECTS,
                     load_project_fn=lambda pid: next((p for p in PROJECTS if p['id'] == pid), None),
                     store_path=sandbox / 'desk.json', signals_path=sandbox / 'signals.jsonl', uploads_root=uploads)
    desk.upsert_presence('alpha', {'desk_agent': 'global:writer'})
    desk_accounts.create_account('x', '@clayrune', account_id='ch-x')
    with desk._store_lock:                      # an account from before consent policies: it may post
        store = desk._read_store()
        store['accounts']['ch-x'].pop('permission_policy', None)
        store['accounts']['ch-x'].pop('permission_policy_version', None)
        desk._write_store(store)

    app = Flask(__name__, static_folder=str(ROOT / 'static'))
    app.register_blueprint(desk_routes.bp)
    app.register_blueprint(desk_agent_chat_routes.bp)         # the Desk bar reads its conversation here
    seed_app = Flask('seed')                                # routes are added to `app` after seeding
    seed_app.register_blueprint(desk_routes.bp)
    seeder = seed_app.test_client()
    made = seeder.post('/api/desk/campaigns?shape=v1', json={
        'id': CID, 'state': 'draft', 'projectId': 'alpha', 'rules': {}, 'map': {'stop': 'what', 'done': []},
        'how': {'budget': {'source': 'own', 'amount': 5}},
        'plan': {'brief': 'b', 'title': 'Live Autopilot', 'accounts': ['ch-x'], 'cadence': {'per_week': 4},
                 'end': {'date': (datetime.now(timezone.utc) + timedelta(days=60)).date().isoformat(), 'post_cap': 10}}})
    assert made.status_code == 201, made.get_json()
    for pid, body, days in [('p-one', 'First post waiting for a look.', 2), ('p-two', 'Second post waiting.', 3),
                            ('p-three', 'Third post waiting.', 4)]:
        pieces.create_piece(CID, 'post', pid, piece_id=pid, body=body, project_id='alpha')
        pieces.add_version(pid, 'ch-x', body=body, version_id=pid + '-v')
        pieces.update_version(pid, pid + '-v', {'state': 'needs_review', 'scheduled_at': at(days)})

    @app.post('/__seed_legacy')
    def seed_legacy():
        """A campaign started under the old flow: running, never approved by a person, its
        30-day first term over for five days, the plan's own end still sixty days out."""
        made_legacy = seeder.post('/api/desk/campaigns?shape=v1', json={
            'id': LEGACY, 'state': 'draft', 'projectId': 'alpha', 'rules': {}, 'map': {'stop': 'what', 'done': []},
            'how': {'budget': {'source': 'none'}},
            'plan': {'brief': 'b', 'title': 'Legacy term', 'accounts': ['ch-x'], 'cadence': {'per_week': 2},
                     'end': {'date': (datetime.now(timezone.utc) + timedelta(days=60)).date().isoformat(), 'post_cap': 10}}})
        assert made_legacy.status_code == 201, made_legacy.get_json()
        day = lambda days: (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()
        term = {'index': 1, 'starts': day(-35), 'ends': day(-5), 'post_cap': None}
        with desk._store_lock:
            store = desk._read_store()
            legacy = store['campaigns'][LEGACY]
            legacy.update(state='running', started_at=at(-35), term=term, terms=[dict(term)])
            desk._write_store(store)
        return jsonify({'id': LEGACY, 'term': term})

    @app.get('/')
    def index(): return send_file(ROOT / 'static/index.html')

    @app.get('/api/projects')
    def projects(): return jsonify(PROJECTS)

    @app.get('/api/config')
    def config(): return jsonify({'desk_v1': True, 'desk_v1_live': True, 'user_timezone': 'UTC'})

    @app.get('/api/characters')
    def characters(): return jsonify(CHARACTERS)

    @app.get('/api/floor')
    def floor(): return jsonify({'bench': []})

    @app.get('/api/local-auth/status')
    def auth_status(): return jsonify({'configured': True})

    @app.get('/__state')
    def state():
        with desk._store_lock:
            return jsonify(desk._read_store())

    @app.get('/assets/<path:name>')
    def assets(name): return send_file(ROOT / 'assets' / name)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Timer(900, server.shutdown).start()           # never outlive a lost smoke
    print(json.dumps({'port': server.server_port, 'campaign': CID, 'legacy': LEGACY, 'passcode': PASSCODE}), flush=True)
    server.serve_forever()
