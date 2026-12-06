#!/usr/bin/env node
// Post preview video: a real film must show a painted, non-black frame in the small
// card, play on tap, pause on a second tap, and say so in words when it fails to load.
// Serves the real static files + a real library mp4 (Range-capable) from its own
// http server, in REAL Chrome (Playwright's bundled Chromium has no H.264).
// Env: PV_CHANNEL=chrome|msedge (default chrome), PV_BEFORE=1 skips the fix (repro),
//      PV_MP4=<path> to use another film.
import assert from 'node:assert/strict';
import http from 'node:http';
import { readFileSync, readdirSync, statSync, createReadStream, mkdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, extname } from 'node:path';
import { chromium } from 'playwright';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const shots = resolve(root, '_scratch/preview_video');
mkdirSync(shots, { recursive: true });
const channel = process.env.PV_CHANNEL || 'chrome';
const BEFORE = process.env.PV_BEFORE === '1';
const dir = resolve(root, 'data/uploads/desk/library/video/Folder-9baf8d221e8c48ebb40a6f359c2a29a4');
const mp4 = process.env.PV_MP4 || resolve(dir, readdirSync(dir).find((f) => f.startsWith('promo-hand-it-over') && f.endsWith('.mp4')));
assert(existsSync(mp4), 'film present: ' + mp4);
const size = statSync(mp4).size;
const TYPES = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.svg': 'image/svg+xml' };

const page_html = `<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><body style="margin:0;background:#fff">
<link rel=stylesheet href="/static/css/desk-v1-post-preview.css">
${BEFORE ? '' : '<link rel=stylesheet href="/static/css/desk-v1-post-preview-video.css">'}
<div id=host style="padding:12px;max-width:560px"></div>
<script type=module>
  window.esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  await import('/static/js/desk-v1-post-preview-skins.js');
  await import('/static/js/desk-v1-post-preview.js');
  ${BEFORE ? '' : "await import('/static/js/desk-v1-post-preview-video.js');"}
  window.__ready = true;
</script>`;

const calls = { media: [], miss: 0 };
const server = http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  if (u.pathname === '/') { res.setHeader('content-type', 'text/html'); return res.end(page_html); }
  if (u.pathname.startsWith('/static/')) {
    const f = resolve(root, '.' + u.pathname);
    if (!f.startsWith(resolve(root, 'static')) || !existsSync(f)) { res.statusCode = 404; return res.end(); }
    res.setHeader('content-type', (TYPES[extname(f)] || 'application/octet-stream') + '; charset=utf-8');
    return res.end(readFileSync(f));
  }
  if (u.pathname === '/film.mp4') {
    const m = /bytes=(\d+)-(\d*)/.exec(req.headers.range || '');
    calls.media.push(req.headers.range || 'full');
    res.setHeader('content-type', 'video/mp4'); res.setHeader('accept-ranges', 'bytes');
    if (!m) { res.setHeader('content-length', size); return createReadStream(mp4).pipe(res); }
    const a = +m[1], b = m[2] ? +m[2] : size - 1;
    res.statusCode = 206; res.setHeader('content-range', `bytes ${a}-${b}/${size}`); res.setHeader('content-length', b - a + 1);
    return createReadStream(mp4, { start: a, end: b }).pipe(res);
  }
  if (u.pathname === '/missing.mp4') { calls.miss++; res.statusCode = 404; return res.end('nope'); }
  res.statusCode = 404; res.end();
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const base = 'http://127.0.0.1:' + server.address().port;

const browser = await chromium.launch({ channel, headless: true, args: ['--autoplay-policy=user-gesture-required'] });
const version = browser.version();
let pass = 0;
const ok = (c, m) => { assert(c, m); pass++; console.log('  ok  ' + m); };

// Mean luma of the painted <video> (0-255), drawn through a canvas; null if nothing readable.
const luma = (page, sel) => page.evaluate((s) => {
  const v = document.querySelector(s); const c = document.createElement('canvas'); c.width = 64; c.height = 36;
  const x = c.getContext('2d'); x.drawImage(v, 0, 0, 64, 36);
  const d = x.getImageData(0, 0, 64, 36).data; let t = 0; for (let i = 0; i < d.length; i += 4) t += (d[i] + d[i + 1] + d[i + 2]) / 3;
  return Math.round(t / (d.length / 4));
}, sel);

const fam = (src, title = 'In their own words') => ({ id: 'f1', title, body: 'Hand it over.', assets: [{ kind: 'video', play: src, title: 'film' }] });
const ch = { platform: 'linkedin', identity: 'Clayrune', label: 'Clayrune' };

try {
  for (const [width, label] of [[1440, 'desktop'], [390, 'mobile']]) {
    console.log(`${label} ${width} (${channel} ${version}${BEFORE ? ', BEFORE fix' : ''})`);
    const ctx = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: width === 390, isMobile: width === 390 });
    const page = await ctx.newPage();
    const errors = []; page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(base + '/');
    await page.waitForFunction(() => window.__ready);

    // 1) small card with a real film
    await page.evaluate(([f, c]) => { document.getElementById('host').innerHTML = window.DeskV1PostPreview.render(f, null, c, {}); }, [fam('/film.mp4'), ch]);
    const v = page.locator('#host video');
    await page.waitForFunction(() => document.querySelector('#host video').readyState >= 2, null, { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(1200);
    const st = await v.evaluate((e) => ({ rs: e.readyState, ns: e.networkState, err: e.error && e.error.code, t: e.currentTime, d: e.duration, vw: e.videoWidth }));
    console.log('  state', JSON.stringify(st));
    ok(st.err == null && st.vw === 1920, 'film decodes in ' + channel + ' (no media error, 1920 wide)');
    const L = await luma(page, '#host video');
    console.log('  painted luma', L, 'at t=', st.t.toFixed(2), 'of', st.d);
    await page.screenshot({ path: resolve(shots, `${BEFORE ? 'before' : 'after'}-${width}-small.png`) });
    ok(L > 40, `small card shows a painted non-black frame (luma ${L} > 40)`);
    if (!BEFORE) {
      ok(st.t > 0.5, 'frame is not the opening one (t=' + st.t.toFixed(1) + 's)');
      const small = await page.locator('#host .desk-v1-pv-card').boundingBox();
      ok(small.width <= width, 'small card fits the viewport (' + Math.round(small.width) + 'px)');
      ok(await page.locator('#host video[controls]').count() === 0, 'small card has no native control bar');
      const playBtn = page.locator('#host [data-pv-video-toggle]');
      ok(await playBtn.isVisible(), 'a play button is visible on the card');
      const box = await playBtn.boundingBox();
      ok(box.width >= 44 && box.height >= 44, 'play target is at least 44px (' + Math.round(box.width) + 'x' + Math.round(box.height) + ')');
      // 2) tap plays, with sound
      await playBtn.click();
      await page.waitForFunction(() => { const e = document.querySelector('#host video'); return !e.paused && e.currentTime > 0.3; }, null, { timeout: 8000 });
      const playing = await v.evaluate((e) => ({ paused: e.paused, muted: e.muted, t: e.currentTime }));
      ok(!playing.paused, 'tap plays the video');
      ok(playing.muted === false, 'it plays with sound (not muted)');
      await page.waitForFunction(() => document.querySelector('#host [data-pv-video-toggle]').getAttribute('aria-label') === 'Pause video', null, { timeout: 3000 });
      ok(true, 'the button now offers Pause');
      await page.screenshot({ path: resolve(shots, `after-${width}-playing.png`) });
      // 3) second tap pauses
      await page.locator('#host [data-pv-video-toggle]').click();
      await page.waitForFunction(() => document.querySelector('#host video').paused);
      ok(true, 'second tap pauses');
      await page.waitForFunction(() => document.querySelector('#host [data-pv-video-toggle]').getAttribute('aria-label') === 'Play video', null, { timeout: 3000 });
      ok(true, 'and the button offers Play again');
    }
    const w = await page.evaluate(() => document.documentElement.scrollWidth);
    ok(w <= width, 'no horizontal overflow (scrollWidth ' + w + ')');

    // 4) a source that 404s says so in words
    await page.evaluate(([f, c]) => { document.getElementById('host').innerHTML = window.DeskV1PostPreview.render(f, null, c, {}); }, [fam('/missing.mp4'), ch]);
    await page.waitForTimeout(1500);
    const txt = await page.locator('#host .desk-v1-pv-card').innerText();
    await page.screenshot({ path: resolve(shots, `${BEFORE ? 'before' : 'after'}-${width}-404.png`) });
    ok(/This video could not be loaded/.test(txt), 'a 404 source says "This video could not be loaded"');
    if (!BEFORE) ok(await page.locator('#host [data-pv-video-toggle]:visible').count() === 0, 'no play button on a dead video');

    // 5) large card keeps native controls and also gets the frame + failure text
    await page.evaluate(([f, c]) => { document.getElementById('host').innerHTML = window.DeskV1PostPreview.render(f, null, c, { large: true }); }, [fam('/film.mp4'), ch]);
    await page.waitForTimeout(1500);
    if (!BEFORE) {
      ok(await page.locator('#host video[controls]').count() === 1, 'large card keeps native controls');
      ok(await luma(page, '#host video') > 40, 'large card also shows a non-black frame');
    }
    await page.screenshot({ path: resolve(shots, `${BEFORE ? 'before' : 'after'}-${width}-large.png`) });

    // 6) through the real popup: tapping the video plays it and does NOT open the modal
    if (!BEFORE) {
      await page.evaluate(([f, c]) => {
        document.getElementById('host').innerHTML = '<div data-where-message id="tile" style="padding:20px">tile</div>' + window.DeskV1PostPreview.buttonHTML('x').replace('<button', '<button id="eye"');
        const info = { fam: f, versionId: null, entries: [{ v: { id: 'v1' }, ch: c }] };
        window.DeskV1PostPreview.bind(document.getElementById('host'), () => info);
        document.getElementById('tile').appendChild(document.getElementById('eye'));
      }, [fam('/film.mp4'), ch]);
      await page.click('#eye');
      await page.waitForSelector('[data-post-preview-pop] video');
      await page.waitForTimeout(800);
      await page.locator('[data-post-preview-pop] [data-pv-video-toggle]').click();
      await page.waitForFunction(() => { const e = document.querySelector('[data-post-preview-pop] video'); return e && !e.paused; }, null, { timeout: 8000 });
      ok(await page.locator('[data-post-preview-modal]').count() === 0, 'tapping the video in the popup plays it and does not open the modal');
      await page.screenshot({ path: resolve(shots, `after-${width}-popup-playing.png`) });
      await page.locator('[data-post-preview-pop] .desk-v1-pv-copy').click({ timeout: 5000 });
      await page.waitForSelector('[data-post-preview-modal]');
      ok(true, 'tapping elsewhere on the popup still opens the larger view');
    }
    ok(errors.length === 0, 'no page errors' + (errors.length ? ': ' + errors[0] : ''));
    await ctx.close();
  }
  console.log(`\nPASS ${pass} checks (${channel} ${version}) rc=0`);
} catch (e) {
  console.error('\nFAIL after ' + pass + ' checks: ' + e.message);
  process.exitCode = 1;
} finally { await browser.close(); server.close(); }
