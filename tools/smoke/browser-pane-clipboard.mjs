// MC-1280: a page's own "Copy" button reaches the clicking viewer's clipboard.
// REAL browser_routes + REAL headless pane Chromium + REAL pane JS, against a
// local test page that copies with writeText, write() and execCommand.
//
// The viewer's clipboard is replaced by a recorder, so this never touches the
// machine's real clipboard. What the recorder notes is what the pane JS asked
// the device to copy, and whether the browser still counted it as a user gesture.
//
// RUN: node tools/smoke/browser-pane-clipboard.mjs   (exit 0 = all pass; ONLY=1440|390 for one width)
// SHOTS=<dir> also writes screenshots.
import { chromium } from 'playwright';
import { spawn } from 'child_process';
import { mkdtempSync, rmSync, mkdirSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import http from 'http';
import net from 'net';

const REPO = new URL('../../', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const SHOTS = process.env.SHOTS;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const fails = [];
const fail = m => { fails.push(m); console.log(`❌ FAIL — ${m}`); };
const ok = m => console.log(`   ok — ${m}`);
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ── the page under test ──────────────────────────────────────────────────────
const HEAD = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;font:18px sans-serif;background:#123;color:#fff}
button,a{display:block;width:100%;height:56px;font-size:18px;border:0;border-bottom:4px solid #123;background:#eee;color:#000}
iframe{display:block;width:100%;height:70px;border:0}textarea{width:90%;height:28px}</style>`;
const COPY_PAGE = other => `${HEAD}<title>Copy test</title>
<button id="wt" onclick="navigator.clipboard.writeText('LINK-writeText').then(()=>log('resolved'))">copy writeText</button>
<button id="w" onclick="navigator.clipboard.write([new ClipboardItem({'text/plain': new Blob(['LINK-write'],{type:'text/plain'})})])">copy write()</button>
<button id="ec" onclick="var t=document.getElementById('t');t.select();log('exec '+document.execCommand('copy'))">copy execCommand</button>
<button id="handler" onclick="document.addEventListener('copy',function h(e){e.clipboardData.setData('text/plain','LINK-handler');e.preventDefault();document.removeEventListener('copy',h)});document.execCommand('copy')">copy handler</button>
<button id="late" onclick="setTimeout(()=>navigator.clipboard.writeText('TOO-LATE'),5500)">copy later</button>
<iframe id="fr" allow="clipboard-write" src="${other}/frame.html"></iframe>
<button id="pop" onclick="window.open('/pop.html')">open a tab</button>
<textarea id="t">LINK-exec</textarea><div id="log"></div>
<script>function log(m){document.getElementById('log').textContent=m}
setTimeout(()=>{navigator.clipboard.writeText('NO-CLICK');document.getElementById('t').select();
  document.execCommand('copy');log('wrote without a click')},1000)</script>`;
const FRAME_PAGE = `${HEAD}<button style="height:70px" onclick="navigator.clipboard.writeText('LINK-frame')">copy in frame</button>`;
const POP_PAGE = `${HEAD}<title>Popup</title><button id="p" style="height:120px" onclick="navigator.clipboard.writeText('LINK-popup')">copy in tab</button>`;

let other = '';
const pages = http.createServer((req, res) => {
  const body = { '/copy.html': COPY_PAGE(other), '/frame.html': FRAME_PAGE, '/pop.html': POP_PAGE }[req.url.split('?')[0]];
  res.writeHead(body ? 200 : 404, { 'Content-Type': 'text/html' });
  res.end(body || 'no');
});
await new Promise(r => pages.listen(0, '127.0.0.1', r));
const pagePort = pages.address().port;
other = `http://localhost:${pagePort}`;          // a second site: an out-of-process frame
const PAGE = `http://127.0.0.1:${pagePort}/copy.html`;

// ── harness ──────────────────────────────────────────────────────────────────
const freePort = () => new Promise(res => {
  const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); });
});
const tmp = mkdtempSync(join(tmpdir(), 'bp-clip-'));
const port = await freePort();
const harness = spawn(process.env.PYTHON || 'python',
  [join(REPO, 'tools/smoke/browser_pane_harness.py'), String(port), tmp], { cwd: REPO, stdio: ['pipe', 'pipe', 'pipe'] });
let harnessOut = '';
harness.stderr.on('data', d => { harnessOut += d; });
await new Promise((res, rej) => {
  const t = setTimeout(() => rej(new Error('harness did not start:\n' + harnessOut)), 30000);
  harness.stdout.on('data', d => { harnessOut += d; if (/READY \d+ \d+/.test(harnessOut)) { clearTimeout(t); res(); } });
  harness.on('exit', c => rej(new Error(`harness exited ${c}:\n${harnessOut}`)));
});
const BASE = `http://127.0.0.1:${port}`;
const browser = await chromium.launch();

// The viewer's clipboard, recorded instead of written.
const RECORDER = () => {
  window.__clip = []; window.__toasts = []; window.__refuse = false;
  window.showToast = m => window.__toasts.push(m);
  navigator.clipboard.writeText = text => {
    if (window.__refuse) return Promise.reject(new DOMException('refused', 'NotAllowedError'));
    window.__clip.push({ text, how: 'writeText', active: navigator.userActivation.isActive });
    return Promise.resolve();
  };
  const exec = document.execCommand.bind(document);
  document.execCommand = (cmd, ...rest) => {
    if (cmd !== 'copy') return exec(cmd, ...rest);
    window.__clip.push({ text: document.activeElement.value, how: 'execCommand', active: navigator.userActivation.isActive });
    return true;
  };
};

async function viewer(opts, sid) {
  const context = await browser.newContext(opts);
  await context.addInitScript(RECORDER);
  const page = await context.newPage();
  page.on('pageerror', e => fail(`page error: ${e.message}`));
  const net_ = { sid: null, clipboard: 0 };
  page.on('request', r => { if (r.url().includes('/api/browser/clipboard')) net_.clipboard++; });
  page.on('response', async r => {
    if (r.url().includes('/api/browser/launch')) net_.sid = (await r.json()).session_id;
  });
  await page.goto(BASE + '/');
  await page.waitForFunction(() => typeof window.openBrowserPane === 'function' && typeof window.bpClipFollow === 'function');
  await page.evaluate(([url, sid]) => window.openBrowserPane(url, 'smoke', sid || undefined), [PAGE, sid || null]);
  await page.waitForFunction(() => {
    const i = document.querySelector('#mc-browser-pane [data-bp="screen"]');
    return i && i.naturalWidth > 0;
  }, null, { timeout: 30000 });
  return { page, context, net: net_ };
}

const api = async (path, body, agent) => {
  const r = await fetch(BASE + path, {
    method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', ...(agent ? { 'X-Harness-Agent': '1' } : {}) },
  });
  return r.json();
};

// Where an element is, via the agent element list (boxes are in pane input px).
async function element(sid, selector) {
  for (let i = 0; i < 60; i++) {
    const d = await api('/api/browser/elements', { session_id: sid, selector }, true);
    const e = d.elements && d.elements[0];
    if (e && e.box) return { ...e, target_id: d.target_id, document_id: d.document_id };
    await sleep(250);
  }
  throw new Error(`no element ${selector}: ${JSON.stringify(await api('/api/browser/elements', { session_id: sid }, true))}`);
}

// `below`: aim that many page px under the element (the element list has no iframes).
async function clientPoint(page, sid, selector, below) {
  const { box } = await element(sid, selector);
  const { frame, view } = await api(`/_harness/session/${sid}`);
  const [vw, vh] = frame && frame[0] ? frame : [view.w, view.h];
  return page.evaluate(([vx, vy, vw, vh]) => {
    const r = document.querySelector('#mc-browser-pane [data-bp="screen"]').getBoundingClientRect();
    const s = Math.min(r.width / vw, r.height / vh);
    return { x: r.left + (r.width - vw * s) / 2 + vx * s, y: r.top + (r.height - vh * s) / 2 + vy * s };
  }, [box.x + box.w / 2, box.y + (below ? box.h * (1 + below / 56) : box.h / 2), vw, vh]);
}

const clips = page => page.evaluate(() => window.__clip);
const offerShown = page => page.locator('#mc-browser-pane [data-bp="clip-offer"]').count();

async function run(label, opts, touch) {
  console.log(`\n── ${label} ──`);
  const { page, context, net: seen } = await viewer(opts);
  const sid = seen.sid;
  const press = async (selector, below) => {
    const p = await clientPoint(page, sid, selector, below);
    if (touch) await page.touchscreen.tap(p.x, p.y);
    else await page.mouse.click(p.x, p.y);
  };
  const expectCopy = async (name, what, doClick) => {
    const before = (await clips(page)).length;
    await doClick();
    await page.waitForFunction(n => window.__clip.length > n, before, { timeout: 6000 }).catch(() => {});
    const all = await clips(page);
    const got = all[before];
    if (!got) fail(`${label}: ${name} — nothing reached the viewer`);
    else if (got.text !== what) fail(`${label}: ${name} — got "${got.text}", expected "${what}"`);
    else if (!got.active) fail(`${label}: ${name} — written after the user gesture had expired`);
    else ok(`${name} → "${got.text}"`);
    if (all.length > before + 1) fail(`${label}: ${name} — written ${all.length - before} times`);
  };

  await element(sid, '#wt');
  await sleep(2500);                                   // the page writes by itself at 1s
  if ((await clips(page)).length || seen.clipboard) fail(`${label}: a write with no click reached the viewer`);
  else ok('page write with no click: dropped');

  const second = await viewer(opts, sid);

  await expectCopy('writeText', 'LINK-writeText', () => press('#wt'));
  await expectCopy('write() text/plain', 'LINK-write', () => press('#w'));
  await expectCopy("execCommand('copy') of a selection", 'LINK-exec', () => press('#ec'));
  await expectCopy('execCommand with a copy handler', 'LINK-handler', () => press('#handler'));
  const toasts = await page.evaluate(() => window.__toasts.filter(t => /^Copied/.test(t)).length);
  if (toasts < 4) fail(`${label}: expected a "Copied" toast per copy, saw ${toasts}`);

  const frames = (await api(`/_harness/session/${sid}`)).clip_frames;
  if (!frames) fail(`${label}: the cross-site iframe was not its own CDP target, so that path is untested`);
  await expectCopy('cross-site iframe (allow="clipboard-write")', 'LINK-frame', () => press('#late', 35));

  // second viewer
  if ((await clips(second.page)).length || second.net.clipboard)
    fail(`${label}: the second viewer received ${JSON.stringify(await clips(second.page))} (${second.net.clipboard} fetches)`);
  else ok('second viewer on the same pane: nothing, not even a fetch');
  await second.context.close();

  // outside the window
  let before = (await clips(page)).length;
  await press('#late');
  await sleep(7000);
  if ((await clips(page)).length !== before) fail(`${label}: a write 5.5s after the click was delivered`);
  else ok('write 5.5s after the click: dropped');

  // agent click
  before = (await clips(page)).length;
  const fetches = seen.clipboard;
  const wt = await element(sid, '#wt');
  const acted = await api('/api/browser/act', { session_id: sid, action: 'click', ref: wt.ref,
    target_id: wt.target_id, document_id: wt.document_id }, true);
  if (!acted.ok) fail(`${label}: agent click failed: ${JSON.stringify(acted)}`);
  await sleep(2000);
  if ((await clips(page)).length !== before || seen.clipboard !== fetches)
    fail(`${label}: an agent's click reached the viewer's clipboard`);
  else ok("agent's /api/browser/act click: dropped");
  await sleep(2500);                                   // agent hold-off over

  // refused write → Copy button
  await page.evaluate(() => { window.__refuse = true; window.__toasts.length = 0; });
  before = (await clips(page)).length;
  await press('#wt');
  const offer = page.locator('#mc-browser-pane [data-bp="clip-offer"]');
  await offer.waitFor({ timeout: 6000 }).catch(() => fail(`${label}: refused write showed no Copy button`));
  if ((await clips(page)).length !== before) fail(`${label}: refused write still recorded a copy`);
  if (await page.evaluate(() => window.__toasts.some(t => /^Copied/.test(t)))) fail(`${label}: claimed "Copied" after a refused write`);
  if (SHOTS) await page.screenshot({ path: join(SHOTS, `clip-offer-${label}.png`) });
  if (await offer.count()) {
    const box = await offer.boundingBox();
    const vp = page.viewportSize();
    if (box.height < 44 || box.x < 0 || box.x + box.width > vp.width || box.y + box.height > vp.height)
      fail(`${label}: Copy button is off screen or too small: ${JSON.stringify(box)}`);
    await page.evaluate(() => { window.__refuse = false; });
    await expectCopy('Copy button', 'LINK-writeText', () => touch ? offer.tap() : offer.click());
    if (await offerShown(page)) fail(`${label}: Copy button stayed after copying`);
  }

  // no clipboard API at all (plain http): the button falls back to execCommand
  await page.evaluate(() => { window.__refuse = true; });
  await press('#w');
  await offer.waitFor({ timeout: 6000 }).catch(() => fail(`${label}: no Copy button the second time`));
  if (await offer.count())
    await expectCopy('Copy button, writeText still refusing', 'LINK-write', () => touch ? offer.tap() : offer.click());
  await page.evaluate(() => { window.__refuse = false; });

  // a tab opened from the pane
  await sleep(300);
  await press('#pop');
  await element(sid, '#p');
  await sleep(1000);
  await expectCopy('tab opened from the pane', 'LINK-popup', () => press('#p'));

  if (SHOTS) await page.screenshot({ path: join(SHOTS, `clip-popup-${label}.png`) });
  await api('/api/browser/stop', { session_id: sid });
  await context.close();
}

try {
  // ONLY=1440 or ONLY=390 runs one width, so the two can run side by side.
  const only = process.env.ONLY;
  if (only !== '390') await run('1440', { viewport: { width: 1440, height: 900 } }, false);
  if (only !== '1440') await run('390', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 }, true);
  // Nothing the page copied may reach a log.
  if (/LINK-|NO-CLICK|TOO-LATE/.test(harnessOut)) fail('copied text appeared in the server output');
  else ok('copied text is in no server output');
} catch (e) {
  fail(e.stack || String(e));
  console.log(harnessOut.slice(-3000));
} finally {
  await browser.close();
  harness.stdin.end();
  await new Promise(r => { harness.on('exit', r); setTimeout(r, 15000); });
  pages.close();
  try { rmSync(tmp, { recursive: true, force: true }); } catch (e) { /* Chromium may still hold a file */ }
}
if (fails.length) { console.log(`\n${fails.length} failure(s)`); process.exit(1); }
console.log('\nbrowser-pane-clipboard smoke: all checks passed');
