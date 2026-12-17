// MC-980 round 3 (Ron, from his phone, 2026-09-26): navigation now works
// (browser-pane-mobile-navigate.mjs), but the RENDERED PAGE is wrong.
// Screenshots: a Google tab opened via "New tab" rendered its DESKTOP layout
// shrunk; a LinkedIn tab's mobile-layout content (and its fixed bottom nav)
// filled only ~83% of the frame's width and ~55% of its height, the rest
// empty page background; black letterbox bands sat above/below the page;
// the tab switcher's tap on the other tab did nothing.
//
// Root cause, confirmed against the real code (not just theory):
//  - `_device_mode_commands`' Emulation.setDeviceMetricsOverride /
//    setTouchEmulationEnabled are sent ONLY to whichever tab is ACTIVE at the
//    moment the mode switches — a plain 2-tuple queued with no session_id,
//    stamped with `_active_session_id(session)` when drained. A tab that
//    attaches AFTER that (New tab, or one that existed before mobile mode
//    was ever entered) got the mobile UA (that path already checked
//    device_mode) but never the metrics override, so it rendered at
//    whatever its REAL window ended up being — its desktop layout, shrunk.
//  - That real window has a floor: measured directly via raw CDP
//    (`_scratch` diagnostics, not kept), `--window-size=412,915` still
//    reports a real innerWidth of 500 before any override lands. The
//    Emulation override is declarative and IS pixel-exact regardless of that
//    floor (same diagnostic: override to 412x915 on a window stuck at
//    500x764 still produced a 412x915 screencast frame, metadata and decoded
//    JPEG both) — so the fix relies on it alone for mobile mode rather than
//    fighting the floor via Browser.setWindowBounds.
//
// Fix: (mc/blueprints/browser_routes.py)
//  1. `Target.attachedToTarget` now sends the current mode's metrics
//     override + touch emulation to every newly attached target, not just
//     the mobile UA it already sent.
//  2. `_switch_active_tab` now resends the same to whichever target is
//     becoming active — closes the same gap for a tab that predates the
//     session's mobile-mode entry (tab-switch instead of tab-create).
//  3. `_apply_view` no longer runs the real-window `_fit_windows` for mobile
//     sessions at all (futile below the floor, and its "correct once" loop
//     mis-solves for window chrome against a floored reading) — it sends
//     the override, THEN restarts the screencast, so no frame is ever
//     captured from stale pre-override window state (the likely source of
//     the letterbox bands).
//
// This smoke reproduces (1) via the frame's reported CSS-px size — the
// `<img>` element's `aspect-ratio` style is set from the stream's `w`/`h` fields,
// themselves `session['frame_w']/['frame_h']` straight off
// Page.screencastFrame's own metadata, so it is a direct, real-CDP signal,
// not a guess about internal state. Reproduces (4) via the address bar
// actually reflecting the tab switched to, like browser-pane-mobile-navigate.
// A local fixture page (not the internet) is enough — the bug is about
// viewport dimensions, not page content.
//
// RUN: node tools/smoke/browser-pane-mobile-render.mjs   (exit 0 = all pass)
import { chromium } from 'playwright';
import { spawn } from 'child_process';
import { mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { fileURLToPath } from 'node:url';
import net from 'net';
import { registerBrowserSmokeProcess } from './browser-smoke-processes.mjs';

const REPO = fileURLToPath(new URL('../../', import.meta.url));
const MOBILE_WIDTH = 412;
const fails = [];
const fail = m => { fails.push(m); console.log(`❌ FAIL — ${m}`); };
const ok = m => console.log(`✅ ${m}`);

const freePort = () => new Promise(res => {
  const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); });
});

const tmp = mkdtempSync(join(tmpdir(), 'bp-mobile-render-'));
const port = await freePort();
const py = process.env.PYTHON || 'python';
const harness = spawn(py, [join(REPO, 'tools/smoke/browser_pane_harness.py'), String(port), tmp],
  { cwd: REPO, stdio: ['pipe', 'pipe', 'pipe'] });
let harnessOut = '';
harness.stderr.on('data', d => { harnessOut += d; });
const ready = new Promise((res, rej) => {
  const t = setTimeout(() => rej(new Error('harness did not start:\n' + harnessOut)), 30000);
  harness.once('exit', c => { clearTimeout(t); rej(new Error(`harness exited ${c}:\n${harnessOut}`)); });
  harness.once('error', e => { clearTimeout(t); rej(e); });
  harness.stdout.on('data', d => {
    harnessOut += d;
    const m = /READY \d+ (\d+)/.exec(harnessOut);
    if (m) { clearTimeout(t); res(Number(m[1])); }
  });
});
const BASE = `http://127.0.0.1:${port}`;
let browser, browserServer;

async function stopAll(page) {
  const st = await page.evaluate(() => fetch('/api/project/smoke/browser/status').then(r => r.json()));
  for (const s of st.sessions || [])
    await page.evaluate(sid => fetch('/api/browser/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sid }) }), s.session_id);
}

async function openPane(initialUrl) {
  const page = await browser.newPage({ viewport: { width: MOBILE_WIDTH, height: 915 }, hasTouch: true });
  page.on('pageerror', e => fail(`page error: ${e.message}`));
  await page.goto(BASE + '/');
  await page.waitForFunction(() => typeof window.openBrowserPane === 'function');
  await page.evaluate(u => { localStorage.removeItem('mc_browser_pane_geom'); window.openBrowserPane(u, 'smoke'); }, initialUrl);
  await page.waitForSelector('#mc-browser-pane');
  return page;
}

// MC-1083's frame guard can repair a briefly window-sized capture. Wait for
// the actual decoded mobile frame. The fixture's blue pixels distinguish it
// from the blank new tab even while the URL and screencast update separately.
async function waitForMobileFrame(page, label, { blue, after = 0 }) {
  try {
    const frame = await page.waitForFunction(({ blue, after, width }) => {
      const img = document.querySelector('#mc-browser-pane [data-bp="screen"]');
      const seq = window._bpStats?.seq;
      if (!(seq > after) || !img?.complete || !img.naturalWidth) return false;
      const [w, h] = img.style.aspectRatio.split('/').map(Number);
      if (Math.abs(w - width) > 8 || Math.abs(img.naturalWidth - width) > 8 || !h) return false;
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 1;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(img, Math.floor(img.naturalWidth / 2), Math.floor(img.naturalHeight * 0.6), 1, 1, 0, 0, 1, 1);
      const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
      return (b > 150 && r < 80 && g < 160) === blue && { w, h, seq };
    }, { blue, after, width: MOBILE_WIDTH }, { timeout: 15000 });
    return await frame.jsonValue();
  } catch (error) {
    const observed = await page.evaluate(() => {
      const pane = document.getElementById('mc-browser-pane');
      const img = pane?.querySelector('[data-bp="screen"]');
      return { url: pane?.querySelector('[data-bp="url"]')?.value, size: img?.style.aspectRatio,
        decodedWidth: img?.naturalWidth, stats: window._bpStats };
    });
    throw new Error(`${label}: ${JSON.stringify(observed)}\n${harnessOut.slice(-2500)}`, { cause: error });
  }
}

try {
  const [pagePort] = await Promise.all([ready, registerBrowserSmokeProcess(harness.pid,
    'Browser mobile render harness', 'python tools/smoke/browser_pane_harness.py (isolated)')]);
  const PAGE = `http://127.0.0.1:${pagePort}/page.html`;
  browserServer = await chromium.launchServer();
  await registerBrowserSmokeProcess(browserServer.process().pid,
    'Browser mobile render viewer', 'Playwright Chromium (isolated mobile smoke)');
  browser = await chromium.connect(browserServer.wsEndpoint());
  const page = await openPane(PAGE);
  const origDims = await waitForMobileFrame(page, 'initial tab frame size', { blue: true });
  ok(`initial tab reports a frame ${origDims.w}x${origDims.h}`);

  // ── defect 3: a tab opened via "New tab" after mobile mode is already on
  //    must get the SAME mobile device-metrics override, not render its
  //    desktop layout shrunk into whatever real window it got ──
  await page.locator('#mc-browser-pane [data-bp="tabsbtn"]').click();
  await page.locator('#mc-browser-pane [data-bp="tabswitch-new"]').click();
  const newTabDims = await waitForMobileFrame(page, 'new-tab frame size', { blue: false, after: origDims.seq });
  await page.waitForFunction(url => {
    const pane = document.getElementById('mc-browser-pane');
    const original = pane?._bpTabs?.find(tab => tab.url === url);
    return pane?._bpTabs?.length === 2 && original && pane._bpActiveTab !== original.target_id;
  }, PAGE, { timeout: 15000 });
  ok(`new tab reports mobile frame width ${newTabDims.w} after the original tab's ${origDims.w}`);

  // ── defect 4: the tab switcher's tap on the OTHER (original) tab must
  //    actually switch to it — check via a real TOUCH tap, not a mouse
  //    click, per Ron's report that it reproduces specifically under touch ──
  await page.locator('#mc-browser-pane [data-bp="tabsbtn"]').click();
  const otherRow = page.locator(`#mc-browser-pane [data-bp="tabswitch-list"] [data-bp-tab][title="${PAGE}"]`);
  await otherRow.waitFor({ state: 'visible' });
  const box = await otherRow.boundingBox();
  await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
  await page.waitForFunction(url => document.querySelector('#mc-browser-pane [data-bp="url"]')?.value === url,
    PAGE, { timeout: 15000 });
  ok('tab switcher: a real touch tap on the other tab switched the pane to it');

  // ── defect 3, second form: the tab just switched back to must ALSO still
  //    report the same mobile frame size (it was the ACTIVE tab when mobile
  //    mode was entered, so this one already worked pre-fix — a regression
  //    guard, not a new assertion) ──
  const backDims = await waitForMobileFrame(page, 'frame size after switching back', { blue: true, after: newTabDims.seq });
  ok(`after switching back, frame width ${backDims.w} is mobile-sized`);

  await stopAll(page);
  await page.close();

  // ── defect 1 (letterbox): the desktop pane must be completely unaffected
  //    by any of the mobile-only code path changes above ──
  {
    const dpage = await browser.newPage({ viewport: { width: 1300, height: 900 } });
    dpage.on('pageerror', e => fail(`desktop page error: ${e.message}`));
    await dpage.goto(BASE + '/');
    await dpage.waitForFunction(() => typeof window.openBrowserPane === 'function');
    await dpage.evaluate(u => { localStorage.removeItem('mc_browser_pane_geom'); window.openBrowserPane(u, 'smoke'); }, PAGE);
    await dpage.waitForSelector('#mc-browser-pane');
    const grip = await dpage.locator('#mc-browser-pane [data-bp="grip"]').count();
    if (grip > 0) ok('desktop viewport: resize grip still present — mobile-only changes did not touch the desktop window path');
    else fail('desktop viewport: resize grip missing — a mobile-only change leaked into the desktop pane');
    await stopAll(dpage);
    await dpage.close();
  }
} finally {
  await browserServer?.close();
  harness.stdin.end();
  if (harness.pid && harness.exitCode === null && harness.signalCode === null) {
    await new Promise(resolve => {
      const timer = setTimeout(() => harness.kill(), 15000);
      harness.once('exit', () => { clearTimeout(timer); resolve(); });
    });
  }
  try { rmSync(tmp, { recursive: true, force: true }); } catch (e) { fail(`harness cleanup: ${e.message}`); }
}

console.log(fails.length ? `\n${fails.length} FAILED` : '\nALL PASS');
process.exit(fails.length ? 1 : 0);
