"""Real Flask/store fixture for the calendar move and resubmit smoke.

Isolated temporary state; no live Desk data, no tick, nothing is ever sent. The
timezone is picked so that it is about noon there now, which makes "a time that
has passed" and "the next day" the same whatever hour the smoke runs.
"""
import faulthandler
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import threading

faulthandler.dump_traceback_later(20)
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flask import Flask, jsonify, request, send_file
from werkzeug.serving import make_server
from mc import desk, desk_accounts, desk_pieces as pieces, desk_release_stamp as stamps
from mc import desk_schedule_rule
from mc.blueprints import desk_routes

logging.getLogger('werkzeug').setLevel(logging.ERROR)
PROJECTS = [dict(id='alpha', name='Alpha', status='active', domain='general', description='', summary='',
                 current_task='Idle', activity_log=[], backlog=[], project_path='/isolated', roster=[],
                 live_agent=None)]

utc_now = datetime.now(timezone.utc)
offset = 12 - utc_now.hour
ZONE = f'Etc/GMT{-offset:+d}' if offset else 'Etc/UTC'     # Etc/GMT signs are inverted
TZ = timezone(timedelta(hours=offset))
today = utc_now.astimezone(TZ).date()

# Two adjacent days of the visible (Sunday first) week, and the hour on them for
# which "on A" has passed and "on B" is still ahead.
if today.weekday() == 5:                                    # Saturday: no tomorrow in view
    day_a, day_b, hour = today - timedelta(days=1), today, 14
else:
    day_a, day_b, hour = today, today + timedelta(days=1), 8
next_month = (today.replace(day=1) + timedelta(days=32)).replace(day=1)


def iso(day, h):
    return datetime(day.year, day.month, day.day, h, tzinfo=TZ).isoformat()


with tempfile.TemporaryDirectory(prefix='calendar-resubmit-') as directory:
    sandbox = Path(directory)
    uploads = sandbox / 'uploads'
    uploads.mkdir()
    desk_routes.wire(load_projects_fn=lambda: PROJECTS,
                     load_project_fn=lambda pid: next((p for p in PROJECTS if p['id'] == pid), None),
                     store_path=sandbox / 'desk.json', signals_path=sandbox / 'signals.jsonl', uploads_root=uploads)
    desk_routes._require_human_passcode = lambda data: None
    desk_schedule_rule._zone = lambda: TZ
    desk_accounts.create_account('blog', 'clayrune.io/blog', account_id='blog')
    app = Flask(__name__, static_folder=str(ROOT / 'static'))
    app.register_blueprint(desk_routes.bp)
    seed_app = Flask('seed')                                # routes are added to `app` after seeding
    seed_app.register_blueprint(desk_routes.bp)
    seeder = seed_app.test_client()
    (uploads / 'overview.png').write_bytes((ROOT / 'assets/desk-thumb-campaign.png').read_bytes())

    def seed(pid, title, when, *, media=False):
        """A post approved through the real route for a future time."""
        pieces.create_piece(None, 'post', title, piece_id=pid, project_id='alpha', body=f'{title}. The body.',
                            load_project=desk_routes.load_project)
        if media:
            pieces.add_asset(pid, path='overview.png')
        pieces.add_version(pid, 'blog', version_id=pid + '-v')
        pieces.update_version(pid, pid + '-v', {'state': 'needs_review', 'scheduled_at': when})
        reply = seeder.post(f'/api/desk/pieces/{pid}/versions/{pid}-v/approve',
                            json={'digest': pieces.get_piece(pid)['versions'][0]['approvalDigest']},
                            headers={'Origin': 'http://localhost'})
        assert reply.status_code == 200, reply.get_json()

    def edit(pid, change):
        with desk._store_lock:
            store = desk._read_store()
            change(store['pieces'][pid]['versions'][0])
            desk._write_store(store)

    def pass_time(ver, when):
        old, ver['scheduled_at'] = ver['scheduled_at'], when
        stamps.carry_time(ver, old, when)

    later = iso(today + timedelta(days=40), 15)
    for pid, title in [('passed', 'Approved video that missed its time'), ('moveit', 'Another missed post'),
                       ('done', 'Already published post')]:
        seed(pid, title, later, media=pid == 'done')
        edit(pid, lambda v: pass_time(v, iso(day_a, hour)))
    edit('done', lambda v: v.update(state='you_reported',
                                    receipt={'posted_at': iso(day_a, hour), 'reported': True,
                                             'post_id': None, 'permalink': None}))
    if day_b == today:
        seed('late', 'Approved for later', later)
        edit('late', lambda v: pass_time(v, iso(day_b, hour)))
    else:
        seed('late', 'Approved for later', iso(day_b, hour))
    seed('month', 'Next month post', iso(next_month.replace(day=10), 15))

    @app.get('/')
    def index(): return send_file(ROOT / 'static/index.html')

    @app.get('/api/projects')
    def projects(): return jsonify(PROJECTS)

    @app.get('/api/config')
    def config(): return jsonify({'desk_v1': True, 'desk_v1_live': True, 'user_timezone': ZONE})

    @app.get('/api/characters')
    def characters(): return jsonify([])

    @app.get('/api/floor')
    def floor(): return jsonify({'bench': []})

    @app.get('/__state')
    def state():
        with desk._store_lock:
            return jsonify(desk._read_store())

    @app.get('/api/serve-image')
    @app.get('/api/serve-file')
    def file():
        try:
            raw = request.args.get('path', '')
            rel = Path(raw).relative_to(uploads).as_posix() if Path(raw).is_absolute() else raw
            return send_file(pieces._resolve_under_uploads(rel))
        except (ValueError, pieces.PieceError) as exc:
            return jsonify({'error': str(exc)}), 404

    @app.get('/assets/<path:name>')
    def assets(name): return send_file(ROOT / 'assets' / name)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Timer(600, server.shutdown).start()           # never outlive a lost smoke
    faulthandler.cancel_dump_traceback_later()
    print('READY ' + json.dumps({'port': server.server_port, 'zone': ZONE, 'offset': offset, 'a': day_a.isoformat(),
                                 'b': day_b.isoformat(), 'hour': hour,
                                 'month': [next_month.replace(day=d).isoformat() for d in (10, 12)]}), flush=True)
    server.serve_forever()
