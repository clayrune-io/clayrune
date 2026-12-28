import assert from 'node:assert/strict';
import { once } from 'node:events';
import http from 'node:http';
import { paneFixture } from './_browser-pane-fixture.mjs';

const reports = [];
const site = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://pane-observers');
  if (url.pathname === '/event') {
    reports.push(JSON.parse(url.searchParams.get('data')));
    res.writeHead(204).end();
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' }).end(`<!doctype html>
    <title>Document observers ${url.pathname}</title>
    <style>body{margin:0}button{width:160px;height:44px}</style>
    <button id="full">Fullscreen</button><button id="pdf">Print</button><button id="check">Detect</button>
    <script>
      const report = data => navigator.sendBeacon('/event?data='+encodeURIComponent(
        JSON.stringify({url: location.href, ...data})));
      function detect(phase) {
        let prepareStack = 0, proxyOwnKeys = 0;
        const old = Error.prepareStackTrace;
        try {
          Error.prepareStackTrace = () => { prepareStack++; return ''; };
          console.debug(new Error('stack serialization probe'));
        } finally {
          Error.prepareStackTrace = old;
        }
        console.debug(Object.create(new Proxy({}, {ownKeys() { proxyOwnKeys++; return []; }})));
        const names = Object.getOwnPropertyNames(window).filter(name => /clayrune/i.test(name));
        report({phase, prepareStack, proxyOwnKeys, names});
      }
      addEventListener('pageshow', e => report({phase: 'show', persisted: e.persisted}));
      document.querySelector('#full').onclick = () => document.documentElement.requestFullscreen();
      document.querySelector('#pdf').onclick = () => window.print();
      document.querySelector('#check').onclick = () => detect('after-use');
      detect('load');
    </script>`);
});
site.listen(0, '127.0.0.1');
await once(site, 'listening');
const origin = host => `http://${host}:${site.address().port}`;
const initial = origin('127.0.0.1') + '/initial';
const first = origin('127.0.0.1') + '/first';
const second = origin('localhost') + '/second';
const fresh = origin('127.0.0.1') + '/new-tab';
const fixture = await paneFixture();

async function observe(phase, url, from) {
  for (let attempt = 0; attempt < 100; attempt++) {
    const report = reports.slice(from).find(value => value.phase === phase && value.url === url);
    if (report) return report;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`No ${phase} report from ${url}: ${JSON.stringify(reports.slice(from))}`);
}

function assertInvisible({ phase, prepareStack, proxyOwnKeys, names }) {
  console.log(`${phase}: prepareStack=${prepareStack} proxyOwnKeys=${proxyOwnKeys} names=${JSON.stringify(names)}`);
  assert.deepEqual([prepareStack, proxyOwnKeys, names], [0, 0, []], phase);
}

try {
  const { page, sid, close } = await fixture.open(initial, 1280);
  const input = async (type, data = {}) => {
    const response = await fixture.api('/api/browser/input', { session_id: sid, type, ...data });
    assert.ok(response.ok, `${type}: ${response.status}`);
  };
  const exit = page.getByRole('button', { name: 'Exit fullscreen', exact: true });
  const click = async x => {
    const state = await (await fixture.api('/_harness/session/' + sid)).json();
    const scale = state.page_scale || 1;
    await input('mouse', { x: x * scale, y: 22 * scale });
  };
  const fullscreen = async () => {
    await click(60);
    await exit.waitFor({ timeout: 10000 });
    await exit.click();
    await exit.waitFor({ state: 'detached' });
  };
  const visit = async (type, url, data) => {
    const from = reports.length;
    await input(type, data);
    const shown = await observe('show', url, from);
    await fullscreen();
    console.log(`PASS ${type} ${new URL(url).pathname} fullscreen (persisted=${shown.persisted})`);
  };
  try {
    const load = await observe('load', initial, 0);
    await fullscreen();
    const pdf = page.locator('[data-bp="downloads"] a').first();
    const busy = page.getByText('print job is busy', { exact: false });
    await click(220);
    await pdf.or(busy).first().waitFor({ timeout: 12000 });
    const after = reports.length;
    await click(390);
    const afterUse = await observe('after-use', initial, after);
    for (const report of [load, afterUse]) assertInvisible(report);
    console.log('PASS load and after fullscreen and native site print');

    await visit('navigate', first, { url: first });
    await visit('navigate', second, { url: second });
    await visit('back', first);
    await visit('forward', second);
    await visit('reload', second);
    await visit('new_tab', fresh, { url: fresh });
    assertInvisible(await observe('load', fresh, 0));
  } finally {
    await close();
  }
} catch (error) {
  console.error(fixture.log());
  throw error;
} finally {
  await fixture.close();
  site.close();
}
