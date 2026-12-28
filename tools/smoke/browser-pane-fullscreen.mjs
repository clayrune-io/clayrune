import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import http from 'node:http';
import { join } from 'node:path';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = [];
const site = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://pane-fullscreen');
  if (url.pathname === '/event') {
    reports.push(JSON.parse(url.searchParams.get('data')));
    res.writeHead(204).end();
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(`<!doctype html>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Fullscreen fixture</title>
    <style>
      body{margin:0;background:#253d56;color:white;font:20px system-ui}
      html:fullscreen{background:#183526}
      button{width:200px;height:44px}
      p{padding-inline:16px}
    </style>
    <button>Fullscreen</button><p>Fullscreen test page</p>
    <script>
      const sample = () => [innerWidth,innerHeight,screen.width,screen.height,!!document.fullscreenElement];
      const report = (kind, trusted) => navigator.sendBeacon('/event?data='+encodeURIComponent(
        JSON.stringify({kind,trusted,screen:sample(),binding:typeof window.clayruneFullscreenChanged})));
      for (const kind of ['resize','fullscreenchange']) addEventListener(kind,e=>report(kind,e.isTrusted));
      document.querySelector('button').onclick = async () => {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await document.documentElement.requestFullscreen();
        report('button', true);
      };
      report('ready', true);
    </script>`);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const fixture = await paneFixture();
const wait = async (fn, detail) => {
  for (let n = 0; n < 120; n++) {
    const value = await fn();
    if (value) return value;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out waiting for ${detail}: ${JSON.stringify(reports.slice(-18))}`);
};

try {
  for (const width of [390, 1280]) {
    const offset = reports.length;
    const viewer = await fixture.open(`http://127.0.0.1:${site.address().port}/fullscreen`, width,
      { sse: width === 390 });
    const { page, sid, mobile, close } = viewer;
    const exitButton = page.getByRole('button', { name: 'Exit fullscreen', exact: true });
    const geometry = async () => (await fixture.api('/_harness/session/' + sid)).json();
    const current = () => reports.slice(offset).at(-1);
    const click = async () => {
      const state = await geometry();
      const screen = page.locator('[data-bp="screen"]');
      await page.waitForFunction(([w, h]) => {
        const image = document.querySelector('[data-bp="screen"]');
        return Math.abs(image.naturalWidth / image.naturalHeight - w / h) < 0.025;
      }, state.frame);
      const button = await screen.evaluate((image, [fw, fh, natural]) => {
        const rect = image.getBoundingClientRect();
        const scale = Math.min(rect.width / fw, rect.height / fh);
        return { x: rect.x + (rect.width - fw * scale) / 2 + 55 * scale * natural,
          y: rect.y + (rect.height - fh * scale) / 2 + 21 * scale * natural };
      }, [...state.frame, state.page_scale || 1]);
      if (mobile) await page.touchscreen.tap(button.x, button.y);
      else {
        await page.mouse.move(button.x, button.y);
        await page.mouse.down();
        await page.mouse.up();
      }
    };
    try {
      await page.waitForFunction(() => document.querySelector('#mc-browser-pane')?._bpActiveTab);
      const base = await wait(async () => {
        const state = await geometry();
        const viewport = await page.locator('[data-bp="screen"]').evaluate(image =>
          [image.parentElement.clientWidth, image.parentElement.clientHeight]);
        return state.view.join() === viewport.join() && state.frame.join() === viewport.join() &&
          current()?.screen.slice(0, 2).join() === viewport.join() && current().screen;
      }, 'window fit').then(screen => screen.slice());
      assert.equal(base[4], false);
      const fitted = [...base.slice(0, 2), ...base.slice(0, 2), true];

      async function enter() {
        await click();
        await exitButton.waitFor({ timeout: 12000 });
        await wait(() => current()?.screen.join() === fitted.join(), `page seeing fitted fullscreen ${fitted}`);
        await wait(async () => {
          const state = await geometry();
          return state.frame.join() === state.view.join();
        }, 'dashboard frame matching the page');
      }

      await enter();
      assert.equal(current().binding, 'undefined');
      assert.ok(reports.slice(offset).some(report => report.kind === 'fullscreenchange' && report.trusted));
      const state = await geometry();
      const refocus = await fixture.api('/api/browser/input', {
        session_id: sid, type: 'viewport', w: state.view[0], h: state.view[1], mobile,
      });
      assert.ok(refocus.ok);
      await page.waitForTimeout(350);
      assert.ok(await exitButton.isVisible());
      assert.deepEqual(current().screen, fitted);
      console.log(`PASS ${width} page and dashboard agree on fullscreen size ${fitted.slice(0, 2).join('x')} after refocus`);
      if (process.env.MC_SMOKE_SCREENSHOTS) {
        mkdirSync(process.env.MC_SMOKE_SCREENSHOTS, { recursive: true });
        await page.screenshot({ path: join(process.env.MC_SMOKE_SCREENSHOTS, `fullscreen-${width}.png`) });
      }

      await page.locator('[data-bp="ime-shadow"]').focus();
      await page.keyboard.press('Escape');
      await exitButton.waitFor({ state: 'detached' });
      await wait(() => current()?.screen.join() === base.join(), 'viewport and screen restored by Escape');
      console.log(`PASS ${width} Escape exits native fullscreen and restores viewport and screen`);

      await enter();
      await exitButton.click();
      await exitButton.waitFor({ state: 'detached' });
      await wait(() => current()?.screen.join() === base.join(), 'viewport and screen restored by the pane control');
      console.log(`PASS ${width} the pane exit control leaves fullscreen`);

      await enter();
      const before = reports.length;
      await click();
      await exitButton.waitFor({ state: 'detached' });
      await wait(() => reports.slice(before).some(r => r.kind === 'button' && !r.screen[4]), 'native site exit');
      await wait(() => current()?.screen.join() === base.join(), 'restore after site exit');
      console.log(`PASS ${width} site exit also restores the viewport`);
    } finally {
      await close();
    }
  }
} catch (error) {
  console.error(JSON.stringify(reports.slice(-20)));
  console.error(fixture.log());
  throw error;
} finally {
  await fixture.close();
  site.close();
}
