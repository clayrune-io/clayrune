"""Local pages shared by the plain Chromium and pane action probes."""

import json
import socket
import time
from urllib.parse import parse_qs, urlsplit


_PAGE = """
<!doctype html><meta charset="utf-8"><title>Browser action fixture</title>
<style>button { position:absolute; left:16px; top:16px; width:145px; height:70px }</style>
<button id="confirm">Confirm test action</button>
<script>
const {mode, outside, nested} = CONFIG;
window.outcome = null;
onmessage = ({data}) => {
    if (data === 'returned' || data === 'framed') window.outcome = data;
};
document.querySelector('button').onclick = async event => {
    try {
        if (mode === 'activation') {
            window.outcome = [event.isTrusted, navigator.userActivation.isActive].join('/');
        } else if (mode === 'immediate' || mode === 'awaited' || mode === 'opener' || mode === 'popup-off-list') {
            if (mode === 'awaited') await fetch('/action-delay');
            const dest = mode === 'popup-off-list' ? outside : '';
            const popup = open(dest + '/action-child?close=' + (mode === 'opener' ? '1' : '0'));
            if (!popup || mode !== 'opener') window.outcome = popup ? 'opened' : 'no popup';
        } else if (mode === 'document-failure' || mode === 'document-transport-failure') {
            const frame = document.createElement('iframe');
            setTimeout(() => {
                frame.src = mode === 'document-failure' ? '/action-http-failure?fixture=private' :
                    '/action-wire-failure?fixture=private';
                document.body.append(frame);
            }, 700);
        } else if (mode === 'iframe' || mode === 'iframe-off-list') {
            const frame = document.createElement('iframe');
            frame.src = (mode === 'iframe' ? nested : outside) + '/action-frame';
            document.body.append(frame);
        } else if (mode === 'passkey') {
            const result = await navigator.credentials.create({publicKey: {
                rp: {name: 'Local fixture'},
                user: {id: Uint8Array.of(1), name: 'test@example.test', displayName: 'Test'},
                challenge: Uint8Array.of(4, 2),
                pubKeyCredParams: [{type:'public-key', alg:-7}],
                timeout: 2000,
            }});
            window.outcome = result.type;
        } else if (mode === 'noise') {
            const responses = await Promise.allSettled(['business', 'tracking'].map(body =>
                fetch('/action-http-failure', {method: 'POST', body}).then(res => res.status)));
            window.outcome = responses.map(response => response.value).join('/');
        } else {
            const dest = mode === 'request' ? nested : mode === 'request-off-list' ? outside : '';
            const response = await fetch(dest + '/action-' + (dest ? 'api' : mode),
                {method: 'POST', body: 'test'});
            window.outcome = String(response.status);
        }
    } catch (error) {
        window.outcome = error.name;
    }
};
</script>
"""


def serve_action_fixture(handler, outside, nested):
    url = urlsplit(handler.path)
    if not url.path.startswith('/action-'):
        return False
    query = parse_qs(url.query)
    status = 200
    if url.path == '/action-page':
        config = {'mode': query['case'][0], 'outside': outside, 'nested': nested}
        page = _PAGE.replace('CONFIG', json.dumps(config))
    elif url.path == '/action-child':
        page = '<!doctype html><p>Popup loaded</p>'
        if query.get('close') == ['1']:
            page += "<script>opener.postMessage('returned', location.origin); close()</script>"
    elif url.path == '/action-frame':
        page = "<!doctype html><script>parent.postMessage('framed', '*')</script>"
    elif url.path == '/action-delay':
        time.sleep(0.15)
        page = 'ready'
    elif url.path == '/action-wire-failure':
        handler.connection.shutdown(socket.SHUT_RDWR)
        handler.close_connection = True
        return True
    else:
        status = 503 if url.path == '/action-http-failure' else 200
        page = 'fixture response'
    handler.send_response(status)
    handler.send_header('Access-Control-Allow-Origin', '*')
    handler.send_header('Content-Type', 'text/html')
    handler.end_headers()
    handler.wfile.write(page.encode())
    return True
