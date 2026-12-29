"""Isolated dashboard fixture. Run only from split-send-ui.mjs."""

import json
import os
from pathlib import Path
import sys

from werkzeug.serving import make_server

root = Path(__file__).resolve().parents[2]
isolated = Path(os.environ['MC_DATA_DIR']).resolve()
assert isolated != root and not (isolated / 'config.json').exists()
sys.path.insert(0, str(root))

import server
from mc import agent_log_version, agent_shim_adopt, log_lines_trim
from mc.blueprints import agent_routes, split_send_routes
from mc.core import TimestampedLines, now_iso
from mc.split_send import SplitUserTurnLine

PROJECT = 'split_send_smoke'
server.CONFIG.update(user_name='Ron', setup_completed=True, walkthrough_done=True)
server.save_project(PROJECT, {
    'id': PROJECT, 'name': 'Clayrune Test', 'project_path': str(isolated),
    'status': 'active', 'domain': 'general', 'emoji': '🧪', 'provider': 'codex',
})


class FixtureProcess:
    def poll(self):
        return None


for sid in ('parent-wide', 'parent-phone'):
    provider = 'codex' if sid == 'parent-wide' else 'claude'
    agent_routes.agent_sessions[sid] = {
        'session_id': sid, 'project_id': PROJECT, 'task': 'Review the chat delivery changes.',
        'status': 'running', 'provider': provider, 'model': 'gpt-6' if provider == 'codex' else 'haiku',
        'mode': 'A' if provider == 'codex' else 'B', 'process_alive': True, 'proc': FixtureProcess(),
        'started_at': now_iso(), 'log_lines': TimestampedLines([
            '> Ron: Review the chat delivery changes.',
            'I’m checking how the current chat handles a turn that is still running.',
        ]),
    }

claude_parent = agent_routes.agent_sessions['parent-phone']
split_send_routes.observe(claude_parent, claude_parent['proc'], {
    'type': 'system', 'subtype': 'init', 'claude_code_version': '2.1.358',
})


def write(proc, raw, **kwargs):
    assert proc is claude_parent['proc']
    frame = json.loads(raw)
    if frame['type'] == 'user':
        message_id, phase = frame['uuid'], 'queued'
    else:
        message_id, phase = frame['request']['message_uuid'], 'cancelled'
    split_send_routes.observe(claude_parent, proc, {
        'type': 'command_lifecycle', 'command_uuid': message_id, 'state': phase,
    })
    return {'ack': 'written'}


def dispatch(project, task, **opts):
    parent = agent_routes.agent_sessions[opts['notify_session']]
    assert project == PROJECT and opts['provider_override'] == parent['provider']
    sid = opts['reuse_session_id']
    agent_routes.agent_sessions[sid] = {
        'session_id': sid, 'project_id': project, 'task': opts['display_task'],
        'status': 'idle', 'provider': parent['provider'], 'model': parent['model'], 'mode': 'A',
        'started_at': now_iso(), 'source': opts['source'], 'trigger_id': opts['trigger_id'],
        'trigger_type': 'manual', '_notify_session': opts['notify_session'],
        '_notify_session_sent': True,
        '_spawned_by': opts['notify_session'], 'log_lines': TimestampedLines([
            '> Ron: ' + opts['display_task'], 'The composer keeps the original attachment references.',
        ]),
    }
    split_send_routes.returned(project, agent_routes.agent_sessions[sid])
    return sid


# Only the external provider is replaced. The dashboard, queue, handoff routes,
# persistence and click handlers all run in the isolated Flask app.
agent_routes._dispatch_agent_internal = dispatch
agent_routes._bounded_stdin_write = write


@server.app.post('/__split_smoke/rebuild/<sid>')
def rebuild(sid):
    with agent_routes.get_manager(PROJECT).lock:
        session = agent_routes.agent_sessions[sid]
        originals = session['log_lines']
        last = next(line for line in reversed(originals) if isinstance(line, SplitUserTurnLine))
        # A rebuilt buffer can insert a plain entry with the same text. Then
        # the real server trim pins user lines, shifting their stream positions.
        source = TimestampedLines(
            ['> Ron: Recovered earlier prompt.', str(last), *originals],
            ts=[None, None, *originals.ts])
        source.extend(f'Fixture output {i}' for i in range(2001))
        trimmed = log_lines_trim.trim(source)
        # The restart checkpoint serializes the lines as strings and restores
        # their types from sidecar data, exercising a true buffer rebuild.
        checkpoint = agent_shim_adopt.project_session({'log_lines': trimmed}, log_tail=len(trimmed))
        rebuilt = agent_shim_adopt.restore_session(json.loads(json.dumps(checkpoint)))['log_lines']
        rebuilt.insert(0, '[terminal:gone:fixture]', ts=None)
        # Publish the synthetic epoch and buffer together, as the real rebuilds do.
        with agent_log_version.lock:
            session.update(log_lines=rebuilt, log_epoch=1)
        assert len(rebuilt) < 2000
    return {'ok': True}


def native_get(app):
    """The Android app re-issues each GET natively, without browser headers."""
    def call(environ, start_response):
        if environ['REQUEST_METHOD'] == 'GET' and environ.get('HTTP_X_SMOKE_PHONE_APP'):
            for name in ('HTTP_ORIGIN', 'HTTP_SEC_FETCH_SITE', 'HTTP_SEC_FETCH_MODE', 'HTTP_SEC_FETCH_DEST'):
                environ.pop(name, None)
        return app(environ, start_response)
    return call


server.app.wsgi_app = native_get(server.app.wsgi_app)

with make_server('127.0.0.1', int(os.environ['MC_PORT']), server.app, threaded=True) as instance:
    print('SPLIT_SMOKE_READY', flush=True)
    instance.serve_forever()
