"""A local stand-in for the Anthropic Messages API, used by survive_restart_proof.py --stub.

The real `claude` CLI is pointed here with ANTHROPIC_BASE_URL. It answers the
main turn with one Bash tool call (`sleep N`) and, once the tool result comes
back, with one line of text (the two strings named in the prompt, joined).
Nothing is sent to Anthropic and nothing is spent.
"""
import json, re, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = []          # one row per request, read by the driver
SLEEP = 45


def _text_of(content):
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict) and b.get('type') == 'text':
            out.append(str(b.get('text', '')))
    return '\n'.join(out)


def _has_tool_result(content):
    return isinstance(content, list) and any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in content)


def decide(body):
    msgs = body.get('messages') or []
    users = [m for m in msgs if m.get('role') == 'user']
    all_user_text = '\n'.join(_text_of(m.get('content')) for m in users)
    m = re.search(r'two strings (\S+) and (\S+) joined', all_user_text)
    has_bash = any((t or {}).get('name') == 'Bash' for t in body.get('tools') or [])
    if m and has_bash:
        if users and _has_tool_result(users[-1].get('content')):
            return 'text', m.group(1) + m.group(2)
        if not any(_has_tool_result(u.get('content')) for u in users):
            return 'tool', f'sleep {SLEEP}'
        return 'text', m.group(1) + m.group(2)
    return 'text', 'OK'


def _sse(kind, value, model):
    mid = 'msg_' + uuid.uuid4().hex[:24]
    ev = [('message_start', {'type': 'message_start', 'message': {
        'id': mid, 'type': 'message', 'role': 'assistant', 'model': model, 'content': [],
        'stop_reason': None, 'stop_sequence': None,
        'usage': {'input_tokens': 12, 'output_tokens': 1,
                  'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0}}})]
    if kind == 'tool':
        ev += [('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {
                    'type': 'tool_use', 'id': 'toolu_' + uuid.uuid4().hex[:22], 'name': 'Bash', 'input': {}}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {
                   'type': 'input_json_delta',
                   'partial_json': json.dumps({'command': value, 'description': 'Wait'})}}),
               ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
               ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use', 'stop_sequence': None},
                                  'usage': {'output_tokens': 24}})]
    else:
        ev += [('content_block_start', {'type': 'content_block_start', 'index': 0,
                                        'content_block': {'type': 'text', 'text': ''}}),
               ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                        'delta': {'type': 'text_delta', 'text': value}}),
               ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
               ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None},
                                  'usage': {'output_tokens': 8}})]
    ev.append(('message_stop', {'type': 'message_stop'}))
    return ''.join(f'event: {n}\ndata: {json.dumps(d)}\n\n' for n, d in ev).encode()


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, format, *args):
        pass

    def _send(self, code, payload, ctype='application/json'):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('request-id', 'req_' + uuid.uuid4().hex[:20])
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        LOG.append({'t': time.time(), 'method': 'GET', 'path': self.path})
        self._send(404, {'type': 'error', 'error': {'type': 'not_found_error', 'message': 'stub'}})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n) or b'{}')
        except ValueError:
            body = {}
        path = self.path.split('?')[0]
        row = {'t': time.time(), 'method': 'POST', 'path': path, 'model': body.get('model'),
               'stream': body.get('stream'), 'tools': len(body.get('tools') or []),
               'messages': len(body.get('messages') or [])}
        if path.endswith('/count_tokens'):
            LOG.append(row)
            return self._send(200, {'input_tokens': 100})
        if not path.endswith('/v1/messages'):
            LOG.append(row)
            return self._send(404, {'type': 'error', 'error': {'type': 'not_found_error', 'message': 'stub'}})
        kind, value = decide(body)
        row.update(answer=kind, value=value)
        LOG.append(row)
        model = body.get('model') or 'claude-haiku-4-5'
        if body.get('stream'):
            return self._send(200, _sse(kind, value, model), 'text/event-stream')
        block = ({'type': 'tool_use', 'id': 'toolu_' + uuid.uuid4().hex[:22], 'name': 'Bash',
                  'input': {'command': value, 'description': 'Wait'}} if kind == 'tool'
                 else {'type': 'text', 'text': value})
        self._send(200, {'id': 'msg_' + uuid.uuid4().hex[:24], 'type': 'message', 'role': 'assistant',
                         'model': model, 'content': [block],
                         'stop_reason': 'tool_use' if kind == 'tool' else 'end_turn', 'stop_sequence': None,
                         'usage': {'input_tokens': 12, 'output_tokens': 8,
                                   'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0}})


class _Quiet(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass      # the CLI is killed with its connections open; a reset here is expected


def start():
    srv = _Quiet(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True, name='anthropic-stub').start()
    return srv, srv.server_address[1]
