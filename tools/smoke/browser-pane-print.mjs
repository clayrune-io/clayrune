import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import http from 'node:http';
import { join } from 'node:path';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = [];
const site = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://pane-print');
  if (url.pathname === '/event') {
    reports.push(JSON.parse(url.searchParams.get('data')));
    res.writeHead(204).end();
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(`<!doctype html>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>PDF from the pane</title>
    <style>body{margin:0}button{width:170px;height:44px}@media print{button{display:none}}</style>
    <button>Print this page</button><main>Travel receipt</main>
    <script>
      const report = (...data) => navigator.sendBeacon('/event?data='+encodeURIComponent(JSON.stringify(data)));
      addEventListener('beforeprint', e => report('beforeprint', e.isTrusted));
      addEventListener('afterprint', e => report('afterprint', e.isTrusted));
      addEventListener('keydown', e => report('key', e.key));
      document.querySelector('button').onclick = () => { print(); report('site-click'); };
      report('ready', String(window.print), typeof window.clayrunePrintRequested);
    </script>`);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const fixture = await paneFixture();

async function waitForReport(offset, kind) {
  for (let i = 0; i < 100; i++) {
    if (reports.slice(offset).some(r => r[0] === kind)) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`No page report for ${kind}: ${JSON.stringify(reports.slice(offset))}`);
}

try {
  for (const width of [390, 1280]) {
    const offset = reports.length;
    const { page, sid, mobile, close } = await fixture.open(
      `http://127.0.0.1:${site.address().port}/print`, width, { sse: width === 390 });
    try {
      await waitForReport(offset, 'ready');
      const pane = page.locator('#mc-browser-pane');
      await page.waitForFunction(() => document.querySelector('#mc-browser-pane')?._bpActiveTab);
      const targetId = await pane.evaluate(win => win._bpActiveTab);
      const req = { session_id: sid, target_id: targetId };
      const agent = await fixture.api('/api/browser/print', req, true);
      assert.equal(agent.status, 403);
      assert.equal((await agent.json()).error, 'human_only');
      assert.equal((await fixture.api('/api/browser/print', { ...req, target_id: 'stale' })).status, 409);
      console.log(`PASS ${width} dashboard print refuses agent and stale target requests`);

      const links = page.locator('[data-bp="downloads"] a');
      const pdf = async index => {
        const link = links.nth(index);
        await link.waitFor({ timeout: 15000 });
        const response = await page.request.get(new URL(await link.getAttribute('href'), page.url()).href);
        assert.equal(response.status(), 200);
        assert.match(response.headers()['content-type'], /^application\/pdf/);
        assert.match(response.headers()['content-disposition'], /^attachment;/);
        const bytes = await response.body();
        assert.equal(bytes.subarray(0, 5).toString(), '%PDF-');
        assert.match(bytes.subarray(-64).toString(), /%%EOF/);
      };

      if (mobile) await page.getByRole('button', { name: 'Menu', exact: true }).click();
      await page.getByRole('button', { name: 'Print to PDF', exact: true }).click();
      await pdf(0);
      await waitForReport(offset, 'afterprint');
      assert.deepEqual(reports.slice(offset).find(r => r[0] === 'ready'),
        ['ready', 'function print() { [native code] }', 'undefined']);
      assert.ok(reports.slice(offset).filter(r => r[0].endsWith('print')).every(r => r[1]));
      console.log(`PASS ${width} pane menu or toolbar delivers a PDF and the page sees trusted print events`);

      const screenshotDir = process.env.MC_SMOKE_SCREENSHOTS;
      if (screenshotDir) {
        mkdirSync(screenshotDir, { recursive: true });
        await page.screenshot({ path: join(screenshotDir, `print-pdf-${width}.png`) });
      }

      await page.locator('[data-bp="ime-shadow"]').focus();
      await page.keyboard.press('Control+p');
      await pdf(1);
      assert.ok(!reports.slice(offset).some(r => r[0] === 'key' && r[1] === 'p'));
      console.log(`PASS ${width} Ctrl+P downloads a PDF from the pane`);

      const screen = page.locator('[data-bp="screen"]');
      const geometry = await (await fixture.api('/_harness/session/' + sid)).json();
      const button = await screen.evaluate((image, [fw, fh]) => {
        const rect = image.getBoundingClientRect();
        const scale = Math.min(rect.width / fw, rect.height / fh);
        return { x: rect.x + (rect.width - fw * scale) / 2 + 43 * scale,
          y: rect.y + (rect.height - fh * scale) / 2 + 22 * scale };
      }, geometry.frame);
      if (mobile) await page.touchscreen.tap(button.x, button.y);
      else {
        await page.mouse.move(button.x, button.y);
        await page.mouse.down();
        await page.mouse.up();
      }
      await waitForReport(offset, 'site-click');
      const busy = page.getByText('The site’s print job is busy.', { exact: false });
      await Promise.race([links.nth(2).waitFor({ timeout: 15000 }), busy.waitFor({ timeout: 15000 })]);
      if (await busy.isVisible()) {
        console.log(`PASS ${width} site-native print reports Chromium's busy job`);
        await page.locator('[data-bp="reload"]').click();
        await page.waitForTimeout(400);
        if (mobile) await page.getByRole('button', { name: 'Menu', exact: true }).click();
        await page.getByRole('button', { name: 'Print to PDF', exact: true }).click();
        await pdf(2);
        console.log(`PASS ${width} reload restores pane printing`);
      } else {
        await pdf(2);
        console.log(`PASS ${width} site-native print delivers a PDF`);
      }
    } finally {
      await close();
    }
  }
} finally {
  await fixture.close();
  site.close();
}
