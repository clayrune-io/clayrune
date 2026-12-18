// Exercise the real browser modules with a synthetic mic and a mocked vendor socket.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { chromium } from 'playwright';

const browser = await chromium.launch({ args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] });
const transcripts = [];
const requests = [];
const updates = [];
const errors = [];
let enabled = false;
let sentTool = false;
let toolAck;
let audioFrames = 0;
let setup;
const validModules = ['voice-chat.js', 'voice-gemini.js', 'voice-capture-worklet.js'];
// The worklet's browser-process loader needs an actual same-origin endpoint.
const server = createServer((req, res) => {
  const path = `/static/js/${validModules[2]}`;
  if (req.url !== path) {
    res.writeHead(404).end();
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/javascript' });
  res.end(readFileSync(new URL(`../..${path}`, import.meta.url)));
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;

try {
  const page = await browser.newPage();
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    const path = url.pathname;
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: `
      <main></main><script type="module">
        import { voiceChatHTML } from '/static/js/voice-chat.js';
        const desktop = voiceChatHTML('voice_test', 'test-chat', true)
          + voiceChatHTML('ordinary', 'other-chat', true) + voiceChatHTML('voice_test', 'mobile', false);
        window.Capacitor = { isNativePlatform: () => true };
        document.querySelector('main').innerHTML = desktop + voiceChatHTML('voice_test', 'native-wide', true);
      </script>` });
    if (validModules.some(name => path === `/static/js/${name}`)) {
      return route.fulfill({ contentType: 'text/javascript', body: readFileSync(new URL(`../..${path}`, import.meta.url)) });
    }
    const prefix = '/api/project/voice_test/voice';
    if (!path.startsWith(prefix)) return route.abort();
    const method = path.slice(prefix.length);
    const body = route.request().postDataJSON();
    requests.push(method);
    let json = { ok: true };
    if (method === '/settings') {
      if (body) {
        assert.equal(body.free_tier_confirmed, true);
        enabled = body.enabled;
      }
      json = { eligible: true, enabled };
    } else if (method === '/session') {
      assert.equal(body.session_id, 'test-chat');
      json = { call_id: 'fixture', token: 'auth_tokens/fake', engine: 'gemini', setup: { model: 'models/gemini-live-1' } };
    } else if (method.endsWith('/relay')) {
      assert.deepEqual(body, { call_id: 'tool-1', message: 'Count the fixture stars.' });
      json.status = 'started';
    } else if (method.endsWith('/updates')) {
      json = updates.shift() || {};
    } else if (method.endsWith('/transcript')) {
      transcripts.push(body);
    } else if (method.startsWith('/history/')) {
      json = { turns: transcripts };
    }
    return route.fulfill({ json });
  });

  await page.routeWebSocket('wss://generativelanguage.googleapis.com/**', socket => {
    assert.equal(new URL(socket.url()).searchParams.get('access_token'), 'auth_tokens/fake');
    socket.onMessage(raw => {
      const msg = JSON.parse(raw);
      if (msg.setup) {
        setup = msg.setup;
        socket.send(JSON.stringify({ setupComplete: {} }));
      }
      if (msg.realtimeInput?.audio) {
        assert.equal(msg.realtimeInput.audio.mimeType, 'audio/pcm;rate=16000');
        assert.equal(Buffer.from(msg.realtimeInput.audio.data, 'base64').length, 640);
        audioFrames++;
        if (!sentTool) {
          sentTool = true;
          updates.push({ kind: 'progress', steps: 1 }, { kind: 'final', text: 'The fixture contains five stars.' });
          socket.send(JSON.stringify({ serverContent: { inputTranscription: { text: 'Count the fixture stars.' }, turnComplete: true } }));
          socket.send(JSON.stringify({ toolCall: { functionCalls: [{ id: 'tool-1', name: 'relay_to_agent', args: { message: 'Count the fixture stars.' } }] } }));
        }
      }
      if (msg.toolResponse) toolAck = msg.toolResponse.functionResponses[0].response;
      if (msg.clientContent?.turnComplete) {
        socket.send(JSON.stringify({ serverContent: { outputTranscription: { text: 'Five stars.' }, interrupted: true } }));
      }
      if (msg.clientContent?.turnComplete === false) requests.push('silent-progress');
    });
  });

  await page.goto(origin);
  const panel = page.locator('clayrune-voice-chat');
  assert.equal(await panel.count(), 1);
  await panel.locator('summary').click();
  await panel.getByRole('checkbox').check();
  assert.equal(await panel.getByRole('button', { name: 'Talk', exact: true }).count(), 0);
  await panel.getByRole('button', { name: 'Enable Talk' }).click();
  await panel.getByRole('button', { name: 'Talk', exact: true }).click();
  await panel.getByText('Listening', { exact: true }).waitFor({ timeout: 12000 }).catch(async error => {
    throw new Error(`${error.message}\nVoice status: ${await panel.getByRole('status').textContent()}\n${errors.join('\n')}`);
  });
  await panel.getByRole('button', { name: 'Voice transcript' }).click();
  await panel.getByText('Voice: Five stars.').waitFor({ timeout: 12000 });
  assert.ok(audioFrames > 0);
  assert.equal(setup.model, 'models/gemini-live-1');
  assert.deepEqual(toolAck, { ok: true, status: 'started' });
  assert.ok(requests.includes('silent-progress'));
  assert.deepEqual(transcripts.map(x => x.role), ['speaker', 'voice']);
  const stop = page.waitForResponse(response => response.url().endsWith('/call/fixture/stop'));
  await panel.getByRole('button', { name: 'End call' }).click();
  assert.equal((await stop).ok(), true);
  assert.deepEqual(errors, []);
  console.log('PASS: dedicated desktop panel, opt-in, PCM capture, acknowledged relay, silent progress, voice transcript and stop');
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
