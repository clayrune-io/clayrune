// MC-1315: the page receives native selection events from pane menus.
import assert from 'node:assert/strict';
import http from 'node:http';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = new Map();
const options = `<option>Initial</option><optgroup label="Unavailable" disabled><option>Disabled group</option></optgroup>
<optgroup label="Choices"><option disabled>Disabled item</option><option hidden>Hidden item</option>
<option>Second</option>${Array.from({ length: 125 }, (_, i) => `<option>Item ${i + 1}</option>`).join('')}<option>Last</option></optgroup>`;
const select = label => `<select id="${label}" style="display:block;width:100%;height:44px" aria-label="${label}">${options}</select>`;
const pageHead = '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0}</style>';

const site = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const run = url.searchParams.get('run');
  if (url.pathname === '/event') {
    reports.get(run)?.push(JSON.parse(url.searchParams.get('entry')));
    res.writeHead(204).end();
    return;
  }
  const script = `<script>function announce(entry) {
      navigator.sendBeacon('/event?run=${run}&entry=' + encodeURIComponent(JSON.stringify(entry)));
    }
    function watch(control) {
      for (const type of ['input', 'change', 'keydown']) control.addEventListener(type, e => {
        announce([control.id, e.type, control.value, e.isTrusted]);
      });
    }</script>`;
  const otherHost = url.hostname === 'localhost' ? '127.0.0.1' : 'localhost';
  const frame = `<iframe style="display:block;width:100%;height:44px;border:0" src="http://${otherHost}:${url.port}/frame?run=${run}"></iframe>`;
  const markup = url.pathname === '/frame' ? select('frame') + '<script>watch(document.querySelector("select"))</script>' :
    select('ordinary') + '<div id="host" aria-label="Shadow"></div>' + frame +
    '<select id="multi" multiple style="display:block;width:100%;height:60px"><option>A</option><option>B</option></select>' +
    `<template id="tpl">${select('shadow')}</template><script>
      const root = document.querySelector('#host').attachShadow({mode:'closed'});
      root.append(document.querySelector('#tpl').content.cloneNode(true));
      watch(root.querySelector('select')); document.querySelectorAll('select').forEach(watch);</script>`;
  const ready = `<script>requestAnimationFrame(() => announce(['ready', '${url.pathname === '/frame' ? 'frame' : 'root'}']));</script>`;
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(pageHead + script + markup + ready);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const fixture = await paneFixture();

async function wait(fn, description) {
  for (let attempt = 0; attempt < 100; ++attempt) {
    if (await fn()) return;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out waiting for ${description}`);
}

async function run(width) {
  const id = randomUUID();
  const events = [];
  reports.set(id, events);
  const viewer = await fixture.open(`http://127.0.0.1:${site.address().port}/?run=${id}`, width);
  const { page, sid, mobile } = viewer;
  try {
    await wait(() => events.filter(e => e[0] === 'ready').length >= 2, 'main and cross-site fixture documents');
    const menu = page.locator('dialog[data-bp="select-menu"]');
    const click = async (y, real = false) => {
      const session = await (await fixture.api(`/_harness/session/${sid}`)).json();
      const point = await page.locator('[data-bp="screen"]').evaluate((image, [fw, fh, cy]) => {
        const r = image.getBoundingClientRect();
        const scale = Math.min(r.width / fw, r.height / fh);
        return { x: r.x + (r.width - fw * scale) / 2 + 100 * scale,
          y: r.y + (r.height - fh * scale) / 2 + cy * scale };
      }, [...session.frame, y]);
      if (mobile && real) await page.touchscreen.tap(point.x, point.y);
      else await page.mouse.click(point.x, point.y);
    };
    const expectValue = async (control, value) => {
      await wait(() => events.some(e => e[0] === control && e[1] === 'change' && e[2] === value), `${control} → ${value}`);
      assert.deepEqual(events.filter(e => e[0] === control), [
        [control, 'input', value, true], [control, 'change', value, true],
      ]);
      console.log(`PASS ${width} ${control}: one trusted input and change`);
    };
    const openMenu = async (y) => {
      // The site's change event can arrive before the pane has dismissed the
      // preceding dashboard dialog. Wait for the frame to accept clicks again.
      await menu.waitFor({ state: 'detached' });
      await click(y, true);
      await menu.waitFor({ state: 'visible', timeout: 12000 });
    };
    await openMenu(22);
    assert.equal(await menu.getByRole('button', { name: 'Disabled group' }).isDisabled(), true);
    assert.equal(await menu.getByRole('button', { name: 'Disabled item' }).isDisabled(), true);
    assert.equal(await menu.getByRole('button', { name: 'Hidden item' }).count(), 0);
    if (process.env.SHOTS) {
      mkdirSync(process.env.SHOTS, { recursive: true });
      await page.screenshot({ path: join(process.env.SHOTS, `select-menu-${width}.png`) });
    }
    const denied = await fixture.api('/api/browser/select-menu', { session_id: sid, index: 0 }, true);
    assert.equal((await denied.json()).error, 'human_only');
    await menu.getByRole('button', { name: 'Last', exact: true }).click();
    await expectValue('ordinary', 'Last');
    await openMenu(66);
    await menu.getByRole('button', { name: 'Second', exact: true }).click();
    await expectValue('shadow', 'Second');
    await openMenu(110);
    await menu.getByRole('button', { name: 'Second', exact: true }).click();
    await expectValue('frame', 'Second');
    await openMenu(22);
    await menu.getByRole('button', { name: 'Cancel' }).click();
    await menu.waitFor({ state: 'detached' });
    assert.equal(events.filter(e => e[0] === 'ordinary').length, 2);
    await page.keyboard.press('ArrowUp');
    await wait(() => events.some(e => e[0] === 'ordinary' && e[1] === 'change' && e[2] === 'Item 125' && e[3]),
      'native keyboard selection after Escape');
    console.log(`PASS ${width} native keyboard after cancel`);
    await click(158);
    await expectValue('multi', 'B');
    assert.equal(await menu.count(), 0);
    console.log(`PASS ${width} labels, disabled and hidden options, cancellation, multi-select and agent refusal`);
  } finally { await viewer.close(); }
}

try {
  for (const width of (process.env.ONLY ? [Number(process.env.ONLY)] : [1280, 390])) await run(width);
} catch (error) {
  console.error(fixture.log());
  throw error;
} finally {
  await fixture.close();
  await new Promise(resolve => site.close(resolve));
}
