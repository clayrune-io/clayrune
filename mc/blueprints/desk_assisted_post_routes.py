"""Human-started: open the account's browser pane, fill in an approved post on the network's own
post screen, then stop. A person presses Share/Post. See mc/desk_assisted_post.py.

Refusals made before the browser is touched answer as plain JSON with their status. Once the
run starts, the reply is an event stream, so the dashboard can show the pane while it is filled
in: `{"type": "pane", ...}` when the pane is open, then one `{"type": "result", "status", "body"}`.
"""
import json
import queue
import threading

from flask import Blueprint, Response, jsonify, request

from mc import desk_assisted_launch as _launch
from mc import desk_assisted_post as _assisted
from mc.blueprints.desk_routes import _human_only
from mc.core import _log

bp = Blueprint('desk_assisted_post', __name__)

_KEEPALIVE_S = 10


def _refusal(e):
    return {'error': str(e), 'code': e.code, **e.extra}


def _failed(e):
    _log(f'[desk_assisted_post] failed: {type(e).__name__}', flush=True)
    return {'error': 'the post could not be filled in; try again', 'code': 'failed'}


@bp.route('/api/desk/pieces/<piece_id>/versions/<version_id>/assisted-post', methods=['POST'])
def assisted_post(piece_id, version_id):
    d = request.get_json(silent=True) or {}
    refused = _human_only('fill in', d, 'a post in the browser pane')
    if refused:
        return refused
    try:
        _assisted.approved_post(piece_id, version_id)
    except _assisted.AssistedError as e:
        return jsonify(_refusal(e)), e.status
    except Exception as e:
        return jsonify(_failed(e)), 500
    project_id = str(d.get('project_id') or '')
    events: queue.Queue = queue.Queue()

    def open_pane(post):
        session = _launch.open_pane(post, project_id)
        events.put({'type': 'pane', **_launch.pane_view(session)})
        return lambda: _launch.release(session)

    def work():
        # Its own thread: a closed tab must not leave the pane half filled in.
        try:
            out = _assisted.prepare(piece_id, version_id, open_pane=open_pane)
            events.put({'type': 'result', 'status': 200, 'body': out})
        except _assisted.AssistedError as e:
            events.put({'type': 'result', 'status': e.status, 'body': _refusal(e)})
        except Exception as e:
            events.put({'type': 'result', 'status': 500, 'body': _failed(e)})

    def stream():
        while True:
            try:
                event = events.get(timeout=_KEEPALIVE_S)
            except queue.Empty:
                yield ': working\n\n'
                continue
            yield f'data: {json.dumps(event)}\n\n'
            if event['type'] == 'result':
                return

    threading.Thread(target=work, daemon=True).start()
    return Response(stream(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})
