import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import http from 'node:http';
import { join } from 'node:path';
import { paneFixture } from './_browser-pane-fixture.mjs';

const site = http.createServer((req, res) => {
  const path = new URL(req.url, 'http://127.0.0.1').pathname;
  if (path === '/fail') {
    req.socket.destroy();
    return;
  }
  if (path === '/redirect') {
    res.writeHead(302, { Location: '/fail?from=redirect' }).end();
    return;
  }
  if (path === '/signin') {
    res.writeHead(401, { 'WWW-Authenticate': 'Basic realm="address smoke"' }).end();
    return;
  }
  const frame = path === '/embedded' ? '<iframe src="/fail?from=frame"></iframe>' : '';
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(
    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><h1>Address test</h1>' + frame);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const origin = `http://127.0.0.1:${site.address().port}`;
const fixture = await paneFixture();

async function run(width, sse) {
  const viewer = await fixture.open(origin + '/initial', width, { sse });
  const { page, sid } = viewer;
  const bar = page.locator('[data-bp="url"]');
  const navigate = async path => {
    const response = await fixture.api('/api/browser/input', { session_id: sid, type: 'navigate', url: origin + path });
    assert.ok(response.ok);
  };
  const live = async () => (await (await fixture.api(`/_harness/session/${sid}`)).json()).live_url;
  const expectAddress = path => page.waitForFunction(
    url => document.querySelector('[data-bp="url"]').value === url, origin + path, { timeout: 12000 });
  const errorDocument = 'chrome-error://chromewebdata/';
  try {
    await navigate('/redirect');
    await expectAddress('/fail?from=redirect');
    assert.equal(await live(), errorDocument);
    if (process.env.SHOTS) {
      mkdirSync(process.env.SHOTS, { recursive: true });
      await page.screenshot({ path: join(process.env.SHOTS, `failed-address-${width}.png`) });
    }
    console.log(`PASS ${width} redirect displays the failed address and keeps the error document URL`);

    await navigate('/embedded');
    await expectAddress('/embedded');
    assert.equal(await live(), origin + '/embedded');
    console.log(`PASS ${width} successful recovery and embedded failure keep the top-level address`);

    await navigate('/signin');
    const prompt = page.locator('[data-bp="http-signin"]');
    await prompt.waitFor({ state: 'visible', timeout: 12000 });
    await expectAddress('/signin');
    assert.equal(await live(), errorDocument);
    await prompt.getByRole('button', { name: 'Cancel' }).click();
    await prompt.waitFor({ state: 'detached' });
    await expectAddress('/signin');
    console.log(`PASS ${width} HTTP challenge and cancellation keep the failed address`);
  } finally { await viewer.close(); }
}

try {
  await run(1280, false);
  await run(390, true);
} finally {
  await fixture.close();
  await new Promise(resolve => site.close(resolve));
}
