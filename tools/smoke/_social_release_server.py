"""MC-1246 real Flask fixture: the real social queue routes over a temporary
folder. Nothing here reads or writes a live project."""
import json
import logging
from pathlib import Path
import sys
import tempfile
import threading
import types

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flask import Flask, jsonify, request, send_file
from werkzeug.serving import make_server
from mc.blueprints import project_routes as pr

logging.getLogger('werkzeug').setLevel(logging.ERROR)
with tempfile.TemporaryDirectory(prefix='social-release-') as directory:
    sandbox = Path(directory)
    data_dir, uploads = sandbox / 'projects', sandbox / 'uploads'
    data_dir.mkdir()
    uploads.mkdir()
    pr.DATA_DIR, pr._DATA_ROOT, pr.UPLOADS_DIR, pr.PROJECTS_BASE = data_dir, sandbox, uploads, sandbox
    pr.get_manager = lambda pid: types.SimpleNamespace(lock=threading.Lock())
    picture = uploads / 'release-shot.png'
    picture.write_bytes((ROOT / 'tools/smoke/fixtures/tiny-thumb.png').read_bytes())

    def project(pid):
        record = json.loads((data_dir / f'{pid}.json').read_text(encoding='utf-8'))
        queue = record.pop('social_queue', [])
        return {'status': 'active', 'domain': 'general', 'activity_log': [], 'backlog': [], **record,
                'social_pending_count': sum(i['status'] == 'pending' for i in queue)}

    def draft(item_id, body, **extra):
        return {'id': item_id, 'platform': 'x', 'body': body, 'media': [], 'originated': False,
                'status': 'pending', 'created_at': '2026-12-01T10:00:00Z', 'decided_at': None,
                'voice': 'personal', 'released_unedited': False, **extra}

    def reset():
        queues = {'card': [draft('card-1', 'First draft as it was read.', media=[str(picture)])],
                  'cross': [draft('cross-1', 'Second draft as it was read.')]}
        for pid, queue in queues.items():
            (data_dir / f'{pid}.json').write_text(json.dumps(
                {'id': pid, 'name': f'Project {pid}', 'social_queue': queue}), encoding='utf-8')

    reset()
    # The queue routes and serve-file are the real ones; these three are the shell's.
    pr.load_projects = lambda: [project('card'), project('cross')]
    app = Flask(__name__, static_folder=str(ROOT / 'static'))
    app.register_blueprint(pr.bp)

    @app.before_request
    def shell():
        fixed = {'/api/projects': lambda: [project('card'), project('cross')],
                 '/api/config': lambda: {},
                 '/api/characters': lambda: []}
        if request.method == 'GET' and request.path in fixed:
            return jsonify(fixed[request.path]())

    @app.get('/')
    def index(): return send_file(ROOT / 'static/index.html')

    @app.post('/__reset')
    def again():
        reset()
        return jsonify({'ok': True})

    @app.post('/__shutdown')
    def shutdown():
        threading.Thread(target=server.shutdown).start()
        return jsonify({'ok': True})

    server = make_server('127.0.0.1', 0, app, threaded=True)
    print(json.dumps({'port': server.server_port}), flush=True)
    server.serve_forever()
