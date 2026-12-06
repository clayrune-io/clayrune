#!/usr/bin/env node
// A film in a campaign's Posts list (What card lead + piece-media thumbs) must show a
// real, non-dark frame instead of an empty dark box, and clicking it must still reach
// the library viewer. Serves the real static files + a real library mp4 (Range-capable)
// in REAL Chrome (Playwright's bundled Chromium has no H.264), at 1440 and 390.
// Env: PV_CHANNEL=chrome|msedge (default chrome), CF_NOSEEK=1 skips the shared
// late-frame script (repro of the dark box), PV_MP4=<path> to use another film.
import assert from 'node:assert/strict';
import http from 'node:http';
import { readFileSync, readdirSync, statSync, createReadStream, mkdirSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, extname } from 'node:path';
import { chromium } from 'playwright';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const shots = resolve(root, '_scratch/card_video_frame');
mkdirSync(shots, { recursive: true });
const channel = process.env.PV_CHANNEL || 'chrome';
const NOSEEK = process.env.CF_NOSEEK === '1';
const dir = resolve(root, 'data/uploads/desk/library/video/Folder-9baf8d221e8c48ebb40a6f359c2a29a4');
const mp4 = process.env.PV_MP4 || resolve(dir, readdirSync(dir).find((f) => f.startsWith('promo-hand-it-over') && f.endsWith('.mp4')));
assert(existsSync(mp4), 'film present: ' + mp4);
const size = statSync(mp4).size;
const TYPES = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html' };

const page_html = `<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><body style="margin:0;background:#fff">
<style>:root{--surface:#fff;--surface2:#eee;--border2:#ccc;--text:#222;--text-dim:#555;--text-faint:#888;--accent:#d97706;--accent-dim:#fde9c8}</style>
<link rel=stylesheet href="/static/css/desk-v1-what.css">
<link rel=stylesheet href="/static/css/desk-v1-what-cards.css">
<link rel=stylesheet href="/static/css/desk-v1-piece-media.css">
<div id=host style="padding:12px;max-width:560px"></div>
<script type=module>
  window.esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  window.DeskV1Kit = { pieceAssets: (f) => f.assets || [], toast: () => {} };
  window.__opened = [];
  window.DeskV1LibraryViewer = { open: (files, i) => window.__opened.push({ kind: files[i].kind, play: files[i].play, i }) };
  await import('/static/js/desk-v1-piece-media.js');
  await import('/static/js/desk-v1-what-cards.js');
  ${NOSEEK ? '' : "await import('/static/js/desk-v1-post-preview-video.js');"}
  window.__ready = true;
</script>`;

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
    res.setHeader('content-type', 'video/mp4'); res.setHeader('accept-ranges', 'bytes');
    if (!m) { res.setHeader('content-length', size); return createReadStream(mp4).pipe(res); }
    const a = +m[1], b = m[2] ? +m[2] : size - 1;
    res.statusCode = 206; res.setHeader('content-range', `bytes ${a}-${b}/${size}`); res.setHeader('content-length', b - a + 1);
    return createReadStream(mp4, { start: a, end: b }).pipe(res);
  }
  res.statusCode = 404; res.end();
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const base = 'http://127.0.0.1:' + server.address().port;

const browser = await chromium.launch({ channel, headless: true });
const version = browser.version();
let pass = 0;
const ok = (c, m) => { assert(c, m); pass++; console.log('  ok  ' + m); };
const luma = (page, sel) => page.evaluate((s) => {
  const v = document.querySelector(s); const c = document.createElement('canvas'); c.width = 64; c.height = 36;
  const x = c.getContext('2d'); x.drawImage(v, 0, 0, 64, 36);
  const d = x.getImageData(0, 0, 64, 36).data; let t = 0; for (let i = 0; i < d.length; i += 4) t += (d[i] + d[i + 1] + d[i + 2]) / 3;
  return Math.round(t / (d.length / 4));
}, sel);

const fam = { id: 'f1', kind: 'video', title: 'In their own words', assets: [{ id: 'a1', kind: 'video', play: '/film.mp4', title: 'film' }] };
const imgFam = { id: 'f2', kind: 'post', title: 'A picture post', assets: [{ id: 'a2', kind: 'image', src: 'data:image/gif;base64,R0lGODlhAQABAAAAACw=', title: 'pic' }] };
const ctx0 = { kindWord: 'Video', channelsText: 'on 1 channel', statusHTML: '', copy: '' };

try {
  for (const [width, label] of [[1440, 'desktop'], [390, 'mobile']]) {
    console.log(`${label} ${width} (${channel} ${version}${NOSEEK ? ', NO late-frame script' : ''})`);
    const ctx = await browser.newContext({ viewport: { width, height: 900 }, hasTouch: width === 390, isMobile: width === 390 });
    const page = await ctx.newPage();
    const errors = []; page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(base + '/');
    await page.waitForFunction(() => window.__ready);
    await page.evaluate(([f, c]) => {
      document.getElementById('host').innerHTML = window.DeskV1WhatCards.cardHTML(f, f.assets, c);
      window.DeskV1PieceMedia.wire(document.getElementById('host'), f, () => {});
    }, [fam, ctx0]);
    await page.waitForFunction(() => [...document.querySelectorAll('#host video')].every((v) => v.readyState >= 2), null, { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(1500);

    ok(await page.locator('.desk-v1-wc-preview video[data-pv-still]').count() === 1, 'card lead draws a <video>, not an empty span');
    ok(await page.locator('.desk-v1-wc-nosrc').count() === 0, 'no empty placeholder span on the card');
    ok(await page.locator('.desk-v1-wc-preview video[src="/film.mp4"]').count() === 1 && await page.locator('.desk-v1-pmed-video[src="/film.mp4"]').count() === 1, 'neither video carries a #t= fragment');
    const cardL = await luma(page, '.desk-v1-wc-preview video');
    const thumbL = await luma(page, '.desk-v1-pmed-video');
    const ts = await page.evaluate(() => [...document.querySelectorAll('#host video')].map((v) => +v.currentTime.toFixed(2)));
    console.log('  luma card', cardL, 'thumb', thumbL, 'currentTime', JSON.stringify(ts));
    await page.screenshot({ path: resolve(shots, `${NOSEEK ? 'noseek' : 'after'}-${width}.png`) });
    ok(cardL > 40, `card preview shows a non-dark frame (luma ${cardL} > 40)`);
    ok(thumbL > 40, `thumbnail shows a non-dark frame (luma ${thumbL} > 40)`);
    ok(ts.every((t) => t > 0.5), 'both are past the opening frame');

    // Clicks still reach the buttons: the video does not intercept them.
    const hit = await page.evaluate(() => {
      const b = document.querySelector('.desk-v1-wc-open'); const r = b.getBoundingClientRect();
      const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      const t = document.querySelector('.desk-v1-pmed-open'); const q = t.getBoundingClientRect();
      const e2 = document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2);
      return [!!e.closest('[data-wc-open]') && e.tagName !== 'VIDEO', !!e2.closest('[data-pmed-open]') && e2.tagName !== 'VIDEO'];
    });
    ok(hit[0] && hit[1], 'a click on the card lead and on the thumb lands on its open button, not on the video');
    await page.locator('.desk-v1-pmed-open').click();
    const opened = await page.evaluate(() => window.__opened);
    ok(opened.length === 1 && opened[0].kind === 'video' && opened[0].play === '/film.mp4', 'clicking the thumb opens the library viewer on the film');
    const playing = await page.evaluate(() => [...document.querySelectorAll('#host video')].some((v) => !v.paused));
    ok(!playing, 'the card videos themselves never play (playback is the viewer\'s)');

    // An image lead is unchanged.
    await page.evaluate(([f, c]) => { document.getElementById('host').innerHTML = window.DeskV1WhatCards.cardHTML(f, f.assets, c); }, [imgFam, { ...ctx0, kindWord: 'Post' }]);
    ok(await page.locator('.desk-v1-wc-preview img.desk-v1-wc-img').count() === 1 && await page.locator('#host video').count() === 0, 'an image lead still draws its <img>');

    const w = await page.evaluate(() => document.documentElement.scrollWidth);
    ok(w <= width, 'no horizontal overflow (scrollWidth ' + w + ')');
    ok(errors.length === 0, 'no page errors' + (errors.length ? ': ' + errors[0] : ''));
    await ctx.close();
  }
  console.log(`\nPASS ${pass} checks (${channel} ${version}) rc=0`);
} catch (e) {
  console.error('\nFAIL after ' + pass + ' checks: ' + e.message);
  process.exitCode = 1;
} finally { await browser.close(); server.close(); }
