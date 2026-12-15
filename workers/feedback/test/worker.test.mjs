import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import worker from '../worker.mjs';

const ENDPOINT = 'https://feedback.clayrune.io/v1/feedback';

function fixture({ limited = false, sendError = false } = {}) {
  const sends = [];
  const keys = [];
  const env = {
    FEEDBACK_RATE_LIMIT: { async limit({ key }) { keys.push(key); return { success: !limited }; } },
    FEEDBACK_EMAIL: { async send(mail) {
      sends.push(mail);
      if (sendError) throw new Error(mail.text);
    } },
  };
  const post = (payload, headers = {}) => worker.fetch(new Request(ENDPOINT, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': '192.0.2.1', ...headers },
    body: JSON.stringify(payload),
  }), env);
  return { env, post, sends, keys };
}

test('sends exact text and optional Reply-To to a fixed recipient', async () => {
  const { post, sends } = fixture();
  const message = '  à\nFeedback & notes 🚀\n\n';
  const replyTo = 'reader+notes@example.com';
  const r = await post({ message, reply_to: replyTo, website: '', to: 'other@example.com', cc: 'other@example.com' });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true });
  assert.deepEqual(sends, [{
    from: 'feedback@clayrune.io', to: 'hello@clayrune.io', subject: 'Clayrune feedback', text: message, replyTo,
  }]);
  const config = readFileSync(new URL('../wrangler.toml.example', import.meta.url), 'utf8');
  assert.match(config, /^destination_address = "hello@clayrune\.io"$/m);
});

test('omits absent Reply-To and rejects a list or header break', async () => {
  const { post, sends } = fixture();
  assert.equal((await post({ message: 'test' })).status, 200);
  assert.equal(Object.hasOwn(sends[0], 'replyTo'), false);
  for (const reply_to of ['a@example.com,b@example.com', 'a@example.com\n', 'a@example.com\r\nBcc: b@example.com']) {
    assert.equal((await post({ message: 'test', reply_to })).status, 400);
  }
  assert.equal(sends.length, 1);
});

test('filled honeypot returns success without using the limiter or mail binding', async () => {
  const { post, sends, keys } = fixture();
  const r = await post({ website: 'spam' });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true });
  assert.deepEqual(sends, []);
  assert.deepEqual(keys, []);
});

test('rate limit uses Cloudflare client IP and rejects over-limit sends', async () => {
  const { post, sends, keys } = fixture({ limited: true });
  const r = await post({ message: 'hello' }, { 'X-Forwarded-For': '192.0.2.99' });
  assert.equal(r.status, 429);
  assert.equal(r.headers.get('Access-Control-Allow-Origin'), '*');
  assert.deepEqual(keys, ['192.0.2.1']);
  assert.deepEqual(sends, []);
});

test('limits message bytes and the request stream even without Content-Length', async () => {
  const { post, sends } = fixture();
  assert.equal((await post({ message: 'é'.repeat(4096) })).status, 200);
  assert.equal((await post({ message: 'é'.repeat(4096) + 'a' })).status, 413);
  assert.equal((await post({ message: 'hello', extra: 'x'.repeat(64 * 1024) })).status, 413);
  assert.equal((await post({ message: 'hello' }, { 'Content-Length': String(64 * 1024 + 1) })).status, 413);
  assert.equal(sends.length, 1);
});

test('allows local and tunnel CORS requests without credentials', async () => {
  const { env, post, sends, keys } = fixture();
  const preflight = await worker.fetch(new Request(ENDPOINT, {
    method: 'OPTIONS',
    headers: {
      Origin: 'http://localhost:5199',
      'Access-Control-Request-Method': 'POST',
      'Access-Control-Request-Headers': 'content-type',
    },
  }), env);
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get('Access-Control-Allow-Methods'), 'POST, OPTIONS');
  assert.equal(preflight.headers.get('Access-Control-Allow-Headers'), 'Content-Type');
  assert.deepEqual(keys, []);
  const sent = await post({ message: 'hello' }, { Origin: 'https://install.example.com' });
  for (const r of [preflight, sent]) {
    assert.equal(r.headers.get('Access-Control-Allow-Origin'), '*');
    assert.equal(r.headers.has('Access-Control-Allow-Credentials'), false);
  }
  assert.equal(sends.length, 1);
});

test('rejects missing client IP and returns a generic error on provider failure', async () => {
  const { post } = fixture({ sendError: true });
  assert.equal((await post({ message: 'hello' }, { 'CF-Connecting-IP': '' })).status, 400);
  const r = await post({ message: 'private feedback' });
  assert.equal(r.status, 503);
  assert.deepEqual(await r.json(), { ok: false, error: 'delivery_unavailable' });
});
