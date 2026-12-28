import assert from 'node:assert/strict';
import { once } from 'node:events';
import http from 'node:http';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = [];
const site = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://pane-save-picker');
  if (url.pathname === '/event') {
    reports.push(JSON.parse(url.searchParams.get('data')));
    res.writeHead(204).end();
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(`<!doctype html>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>File picker fixture</title>
    <style>body{margin:0}button,input{display:block;box-sizing:border-box;width:240px;height:44px}</style>
    <button id="save">Choose save destination</button>
    <button id="fallback">Save with download fallback</button>
    <input type="file">
    <script>
      const send = (...data) => navigator.sendBeacon('/event?data='+encodeURIComponent(JSON.stringify(data)));
      for (const id of ['save','fallback']) document.querySelector('#'+id).onclick = async () => {
        try {
          await showSaveFilePicker({suggestedName:'pane-fixture.txt'});
          send(id,'native-handle');
        } catch (error) {
          send(id,error.name);
          if (id === 'fallback') {
            const link = document.createElement('a');
            link.href = URL.createObjectURL(new Blob(['saved using the fallback'],{type:'text/plain'}));
            link.download = 'pane-fixture.txt';
            link.click();
          }
        }
      };
      send('ready',typeof showSaveFilePicker);
    </script>`);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const fixture = await paneFixture();

async function wait(fn, label) {
  for (let i = 0; i < 100; i++) {
    if (await fn()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out waiting for ${label}. Page events ${JSON.stringify(reports.slice(-10))}`);
}

try {
  for (const width of [390, 1280]) {
    const offset = reports.length;
    const { page, sid, mobile, close } = await fixture.open(
      `http://127.0.0.1:${site.address().port}/save`, width, { sse: width === 390 });
    try {
      await page.waitForFunction(() => document.querySelector('#mc-browser-pane')?._bpActiveTab);
      const geometry = async () => (await fixture.api('/_harness/session/' + sid)).json();
      const screen = page.locator('[data-bp="screen"]');
      await wait(async () => {
        const state = await geometry();
        const view = await screen.evaluate(img => [img.parentElement.clientWidth, img.parentElement.clientHeight]);
        return state.frame.join() === view.join() && reports.slice(offset).some(event => event[0] === 'ready');
      }, 'settled pane and page readiness');
      await page.evaluate(() => {
        window.pickerNotices = [];
        const toast = window.showToast;
        window.showToast = text => {
          if (text.includes('file picker is unavailable')) window.pickerNotices.push(text);
          toast?.(text);
        };
      });
      const click = async row => {
        const state = await geometry();
        const point = await screen.evaluate((img, [w, h, cy]) => {
          const rect = img.getBoundingClientRect();
          const scale = Math.min(rect.width / w, rect.height / h);
          return { x: rect.x + (rect.width - w * scale) / 2 + 36 * scale,
            y: rect.y + (rect.height - h * scale) / 2 + cy * scale };
        }, [...state.frame, row * 44 + 21]);
        if (mobile) await page.touchscreen.tap(point.x, point.y);
        else {
          await page.mouse.move(point.x, point.y);
          await page.mouse.down();
          await page.mouse.up();
        }
      };
      const observed = (kind, result) => reports.slice(offset).some(e => e[0] === kind && e[1] === result);
      const upload = page.locator('[data-bp="filechooser-overlay"]');
      const links = page.locator('[data-bp="downloads"] a');

      await click(0);
      await wait(() => observed('save', 'AbortError'), 'native abort');
      await page.waitForFunction(() => window.pickerNotices.length === 1);
      assert.ok(await upload.isHidden());
      assert.equal(await links.count(), 0);
      assert.ok(observed('ready', 'function'));
      assert.ok(!observed('save', 'native-handle'));
      console.log(`PASS ${width} native picker aborts, the dashboard explains it, and no upload dialog opens`);

      await click(1);
      await wait(() => observed('fallback', 'AbortError'), 'fallback after the native abort');
      await links.first().waitFor({ timeout: 10000 });
      const response = await page.request.get(new URL(await links.first().getAttribute('href'), page.url()).href);
      assert.equal(response.status(), 200);
      assert.equal(await response.text(), 'saved using the fallback');
      assert.equal(await page.evaluate(() => window.pickerNotices.length), 1);
      console.log(`PASS ${width} the site’s fallback supplies the expected bytes with no repeat notice`);

      await click(2);
      await upload.waitFor({ timeout: 10000 });
      await upload.getByRole('button', { name: 'Cancel', exact: true }).click();
      await upload.waitFor({ state: 'hidden' });
      assert.equal(await page.evaluate(() => window.pickerNotices.length), 1);
      console.log(`PASS ${width} an HTML upload still opens its normal dashboard picker`);
    } finally {
      await close();
    }
  }
} finally {
  await fixture.close();
  site.close();
}
