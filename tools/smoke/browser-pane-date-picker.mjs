// Record value and event provenance from inside the sites served by this fixture.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdirSync } from 'node:fs';
import http from 'node:http';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = new Map();
const control = (id, type, attrs = '') => `<input id="${id}" type="${type}" ${attrs}>`;
const style = 'display:block;position:relative;box-sizing:border-box;width:228px;height:42px;font-size:16px';
const indicator = 'input::-webkit-calendar-picker-indicator{position:absolute;right:4px;width:24px;height:24px;margin:0;padding:0}';
const css = `<style>body{margin:0}input,iframe{${style};border:1px solid #888}iframe{border:0}${indicator}</style>`;
const site = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const run = url.searchParams.get('run');
  if (url.pathname === '/event') {
    reports.get(run)?.push(JSON.parse(url.searchParams.get('entry')));
    res.writeHead(204).end();
    return;
  }
  const frame = url.pathname === '/frame';
  const inputs = frame ? control('frame', 'week', 'value="2027-W07" min="2027-W01" step="2"') :
    control('german', 'date', 'lang="de" value="2027-02-13" min="2027-02-11" max="2027-02-21" step="2" required') +
    control('clock', 'time', 'lang="en-US" value="12:30" min="06:00" max="23:30" step="900"') +
    control('appointment', 'datetime-local', 'lang="de" value="2027-02-13T13:12:34.123" step=".001"') +
    '<div id="host"></div>' +
    `<iframe src="http://localhost:${url.port}/frame?run=${run}"></iframe>` +
    control('typed', 'date', 'lang="de" value="2027-02-13"') + control('custom', 'text') +
    control('blocked', 'date', 'lang="de" value="2027-02-13"') +
    control('readonly', 'date', 'readonly value="2027-02-13"');
  const script = `<script>
    function announce(entry) {
      navigator.sendBeacon('/event?run=${run}&entry=' + encodeURIComponent(JSON.stringify(entry)));
    }
    function watch(input) {
      for (const type of ['input', 'change', 'keydown', 'click']) input.addEventListener(type, e => {
        announce([input.id, e.type, input.value, e.isTrusted, e.key]);
        if (input.id === 'blocked' && type === 'keydown' && /[0-9]/.test(e.key)) e.preventDefault();
        if (input.id === 'custom' && type === 'click') input.value = 'Custom calendar opened';
      });
    }
    document.querySelectorAll('input').forEach(watch);
    const root = document.querySelector('#host')?.attachShadow({mode:'closed'});
    if (root) {
      root.innerHTML = '<style>input{${style}}${indicator}</style>${control('shadow', 'month', 'lang="en-US" value="2027-02"')}';
      watch(root.querySelector('input'));
    }
    requestAnimationFrame(() => announce(['ready', '${frame ? 'frame' : 'root'}']));
  </script>`;
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(
    '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' + css + inputs + script);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
process.env.MC_SMOKE_LANG_CONTROLS = '1';
const fixture = await paneFixture();

async function wait(fn, description) {
  for (let attempt = 0; attempt < 100; attempt++) {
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
  const picker = page.locator('dialog[data-bp="date-picker"]');
  const apply = picker.getByRole('button', { name: 'Apply', exact: true });
  const clear = picker.getByRole('button', { name: 'Clear', exact: true });
  const clickField = async (row, x = 213) => {
    const session = await (await fixture.api(`/_harness/session/${sid}`)).json();
    const point = await page.locator('[data-bp="screen"]').evaluate((image, [fw, fh, cx, cy]) => {
      const r = image.getBoundingClientRect();
      const scale = Math.min(r.width / fw, r.height / fh);
      return { x: r.x + (r.width - fw * scale) / 2 + cx * scale,
        y: r.y + (r.height - fh * scale) / 2 + cy * scale };
    }, [...session.frame, x, row * 42 + 21]);
    if (mobile) {
      await page.touchscreen.tap(point.x, point.y);
    } else {
      // Match a pointer arriving over the control before pressing it. The pane
      // throttles mousemove to one every 55ms.
      await page.waitForTimeout(60);
      await page.mouse.move(point.x, point.y);
      await page.mouse.down();
      await page.mouse.up();
    }
  };
  const open = async row => { await clickField(row); await picker.waitFor({ timeout: 12000 }); };
  const submit = async () => { await apply.click(); await picker.waitFor({ state: 'detached' }); };
  const changed = async (field, value, since = 0) => {
    const entries = () => events.slice(since).filter(e => e[0] === field && ['input', 'change'].includes(e[1]));
    await wait(() => entries().some(e => e[1] === 'change' && e[2] === value), `${field} reaching ${value}`);
    assert.ok(entries().some(e => e[1] === 'input' && e[2] === value));
    assert.ok(entries().every(e => e[3]), JSON.stringify(entries()));
    assert.equal(entries().at(-1)[2], value);
  };
  const answer = async (prompt, action, value, agent) => {
    const response = await fixture.api('/api/browser/date-picker', { session_id: sid, target_id: prompt.target_id,
      id: prompt.id, action, value }, agent);
    return [response.status, (await response.json()).error];
  };

  try {
    await wait(() => events.filter(e => e[0] === 'ready').length >= 2, 'main and cross-site form');
    await open(0);
    assert.equal(await picker.getByLabel('Date', { exact: true }).inputValue(), '2027-02-13');
    assert.equal(await clear.count(), 0);
    for (const day of ['10', '14', '22']) assert.ok(await picker.locator(`[data-date="2027-02-${day}"]`).isDisabled());
    const prompt = await (await fixture.api(`/_harness/date-picker/${sid}`)).json();
    assert.deepEqual(await answer(prompt, 'apply', '2027-02-15', true), [403, 'human_only']);
    for (const invalid of ['', '2027-02-10', '2027-02-14', '2027-02-22', '2027-02-30']) {
      assert.deepEqual(await answer(prompt, 'apply', invalid), [400, 'invalid_date_value']);
    }
    if (process.env.SHOTS) {
      mkdirSync(process.env.SHOTS, { recursive: true });
      await page.screenshot({ path: join(process.env.SHOTS, `date-picker-${width}.png`) });
    }
    await picker.locator('[data-date="2027-02-15"]').click();
    await submit();
    await changed('german', '2027-02-15');
    const digits = events.filter(e => e[0] === 'german' && e[1] === 'keydown' && /^[0-9]$/.test(e[4]));
    assert.equal(digits.map(e => e[4]).join(''), '15022027', 'German day/month/year segment order');
    assert.deepEqual(await answer(prompt, 'apply', '2027-02-17'), [409, 'date_picker_changed']);
    console.log(`PASS ${width} German date order, trusted changes, min/max/step, required and refused answers`);

    await open(1);
    await picker.getByLabel('Time', { exact: true }).fill('08:15');
    await submit();
    await changed('clock', '08:15');
    await open(1);
    const clearing = events.length;
    await clear.click();
    await picker.waitFor({ state: 'detached' });
    await changed('clock', '', clearing);
    console.log(`PASS ${width} time and optional Clear deliver trusted changes`);

    await open(2);
    await picker.getByLabel('Date', { exact: true }).fill('2027-04-04');
    await picker.getByLabel('Time', { exact: true }).fill('17:23:45.006');
    await submit();
    await changed('appointment', '2027-04-04T17:23:45.006');
    console.log(`PASS ${width} datetime-local with millisecond precision`);

    await open(3);
    await picker.getByLabel('Month', { exact: true }).fill('2027-03');
    await submit();
    await changed('shadow', '2027-03');
    await open(4);
    await picker.getByLabel('Week', { exact: true }).fill('2027-W09');
    await submit();
    await changed('frame', '2027-W09');
    console.log(`PASS ${width} month in closed shadow and week in cross-site iframe`);

    await open(5);
    await picker.getByRole('button', { name: 'Cancel' }).click();
    await picker.waitFor({ state: 'detached' });
    assert.equal(events.filter(e => e[0] === 'typed' && e[1] === 'input').length, 0);
    await clickField(5, 9);
    await page.keyboard.press('ArrowUp');
    await changed('typed', '2027-02-14');
    for (const key of ['1', '6']) {
      const response = await fixture.api('/api/browser/input', { session_id: sid, type: 'key', key });
      assert.ok(response.ok);
    }
    await changed('typed', '2027-02-16');
    await clickField(6, 100);
    await wait(() => events.some(e => e[0] === 'custom' && e[1] === 'click'), 'custom text-field click');
    assert.equal(await picker.count(), 0);
    await clickField(8);
    assert.equal(await picker.count(), 0);
    console.log(`PASS ${width} Cancel, direct typing, custom text control and read-only field`);

    await open(7);
    await picker.locator('[data-date="2027-02-15"]').click();
    await submit();
    await page.waitForFunction(() => document.body.dataset.toast?.includes('did not accept'));
    await open(0);
    await picker.getByRole('button', { name: 'Cancel' }).click();
    await picker.waitFor({ state: 'detached' });
    console.log(`PASS ${width} page-rejected entry is reported and the pane remains usable`);
  } catch (error) {
    console.error(JSON.stringify(events.slice(-45)), fixture.log().slice(-3000));
    throw error;
  } finally { await viewer.close(); }
}

try {
  for (const width of process.env.ONLY ? [Number(process.env.ONLY)] : [1280, 390]) await run(width);
} finally {
  await fixture.close();
  await new Promise(resolve => site.close(resolve));
}
