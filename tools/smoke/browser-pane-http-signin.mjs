// Real browser-pane UI and browser HTTP authentication, against a loopback fixture.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import http from 'node:http';
import { join } from 'node:path';
import { paneFixture } from './_browser-pane-fixture.mjs';

// Local fixture values only. They are generated for each run and never printed.
const username = randomUUID();
const password = randomUUID();
const nonce = randomUUID();
const basic = 'Basic ' + Buffer.from(`${username}:${password}`).toString('base64');
const digest = text => createHash('sha256').update(text).digest('hex');
const hits = [];
const site = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const authorization = req.headers.authorization || '';
  const isDigest = url.pathname.startsWith('/digest');
  const needsAuth = url.pathname.startsWith('/basic') || isDigest || req.method === 'POST';
  let accepted = req.method !== 'POST' && authorization === basic;
  if (isDigest) {
    const fields = Object.fromEntries(Array.from(authorization.matchAll(/(\w+)=(?:"([^"]*)"|([^,\s]+))/g),
      ([, name, quoted, plain]) => [name, quoted ?? plain]));
    const ha1 = digest(`${username}:test:${password}`);
    const ha2 = digest(`${req.method}:${req.url}`);
    accepted = fields.username === username && fields.nonce === nonce && fields.uri === req.url &&
      fields.response === digest(`${ha1}:${nonce}:${fields.nc}:${fields.cnonce}:auth:${ha2}`);
  }
  hits.push({ path: url.pathname, method: req.method, auth: Boolean(authorization), accepted });
  if (needsAuth && !accepted) {
    const challenge = isDigest ? `Digest realm="test", nonce="${nonce}", algorithm=SHA-256, qop="auth"` :
      `Basic realm="${req.method === 'POST' ? 'form-only' : 'test'}"`;
    res.writeHead(401, { 'WWW-Authenticate': challenge, 'Content-Type': 'text/html' }).end('<p>401</p>');
    return;
  }
  const content = url.pathname === '/form' ? '<form method="post" action="/submit"><button id="site" style="position:fixed;inset:0;width:100%;height:100%">Submit form</button></form>' :
    `<h1 id="site">${needsAuth ? 'Access granted' : 'Ordinary page'}</h1>`;
  const consoleCheck = needsAuth ? `<script>console.error(${JSON.stringify(username)}, ${JSON.stringify(password)})</script>` : '';
  res.writeHead(200, { 'Content-Type': 'text/html', 'Cache-Control': 'no-store' }).end(
    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' + content + consoleCheck);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const origin = `http://127.0.0.1:${site.address().port}`;
const fixture = await paneFixture();

async function wait(fn, description) {
  for (let i = 0; i < 100; i++) {
    if (await fn()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out waiting for ${description}. ${JSON.stringify(hits)}`);
}

async function run(width) {
  const initialChallenge = width < 960;
  const basicPath = `/basic/${width}/secured?from=menu`;
  const viewer = await fixture.open(origin + (initialChallenge ? basicPath : '/plain'), width);
  const { sid, page } = viewer;
  const prompt = page.locator('[data-bp="http-signin"]');
  const api = async (path, body) => (await fixture.api(path, body)).json();
  const navigate = url => api('/api/browser/input', { session_id: sid, type: 'navigate', url: origin + url });
  const device = async text => (await api(`/_harness/device/${sid}`)).device?.site === text;
  const waitPrompt = () => prompt.waitFor({ state: 'visible', timeout: 12000 });
  const fill = async pass => {
    await prompt.getByLabel('Username').fill(username);
    await prompt.getByLabel('Password').fill(pass);
    await prompt.getByRole('button', { name: 'Sign in', exact: true }).click();
  };
  try {
    if (!initialChallenge) {
      await wait(() => device('Ordinary page'), 'ordinary page');
      assert.equal(await prompt.count(), 0);
      await navigate(basicPath);
    }
    // Use Basic and Digest on different non-overlapping paths so Chromium's
    // same-origin Basic preauthentication cannot satisfy the Digest fixture.
    await waitPrompt();
    assert.equal(await prompt.getByText(origin, { exact: true }).count(), 1);
    const refused = await fixture.api('/api/browser/http-signin', { session_id: sid, action: 'submit' }, true);
    assert.equal((await refused.json()).error, 'human_only');
    const countAtPrompt = hits.filter(h => h.path === `/basic/${width}/secured`).length;
    await prompt.getByRole('button', { name: 'Cancel' }).click();
    await prompt.waitFor({ state: 'detached' });
    assert.equal(hits.filter(h => h.path === `/basic/${width}/secured`).length, countAtPrompt);
    console.log(`PASS ${width} site label, cancellation and agent answer refusal`);

    await api('/api/browser/auth-trace', { session_id: sid, on: true });
    await navigate(basicPath);
    await waitPrompt();
    if (process.env.SHOTS) {
      mkdirSync(process.env.SHOTS, { recursive: true });
      await page.screenshot({ path: join(process.env.SHOTS, `http-signin-${width}.png`) });
    }
    await fill('incorrect');
    await waitPrompt();
    assert.equal(await prompt.getByLabel('Password').inputValue(), '');
    await fill(password);
    await wait(() => device('Access granted'), 'Basic access granted');
    assert.equal(hits.filter(h => h.path === `/basic/${width}/secured` && h.accepted).length, 1);
    const trace = JSON.stringify(await api(`/api/browser/auth-trace?session_id=${sid}`));
    assert.ok(![username, password, basic].some(value => trace.includes(value)), 'secret appeared in auth trace');
    console.log(`PASS ${width} Basic rejected password, successful authorization and trace redaction`);

    await navigate(`/digest/${width}/secured`);
    await waitPrompt();
    await fill(password);
    await wait(() => hits.some(h => h.path === `/digest/${width}/secured` && h.accepted), 'Digest verified by site');
    await wait(() => device('Access granted'), 'Digest access granted');
    console.log(`PASS ${width} Digest authorization verified by the site`);

    await navigate('/form');
    const before = hits.filter(h => h.method === 'POST').length;
    await wait(() => device('Submit form'), 'form loaded');
    const box = await page.locator('[data-bp="screen"]').boundingBox();
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await wait(() => hits.filter(h => h.method === 'POST').length > before, 'original POST');
    await waitPrompt();
    assert.equal(await prompt.getByRole('button', { name: 'Sign in', exact: true }).count(), 0);
    await prompt.getByRole('button', { name: 'Cancel' }).click();
    assert.equal(hits.filter(h => h.method === 'POST').length, before + 1);
    await navigate('/plain');
    await wait(() => device('Ordinary page'), 'ordinary navigation after auth');
    console.log(`PASS ${width} POST sent once and ordinary navigation resumed`);
  } finally { await viewer.close(); }
}

try {
  for (const width of (process.env.ONLY ? [Number(process.env.ONLY)] : [1280, 390])) await run(width);
} catch (error) {
  console.error(JSON.stringify(hits));
  console.error(fixture.log());
  throw error;
} finally {
  await fixture.close();
  await new Promise(resolve => site.close(resolve));
}
