// An upload is given up when no byte moves for a while, not after a total time
// (_xhrUploadForm in static/js/project-actions.js). A real server on a real
// socket, which reads the body slowly, stops reading, or never answers.
// The page's limit is 60 s; here it is 1.5 s.
//
// RUN: node tools/smoke/slow-upload-is-not-cut.mjs [root of another checkout]
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = process.argv[2] ? resolve(process.argv[2]) : resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const MB = 1048576, LIMIT = 1500, SIZE = 24 * MB;
const got = {};

const server = createServer((req, res) => {
  const path = new URL(req.url, 'http://x').pathname;
  if (path === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(html); }
  if (files[path]) { res.writeHead(200, { 'Content-Type': files[path][0] }); return res.end(files[path][1]); }
  const how = path.match(/^\/up\/(\w+)$/)?.[1];
  if (!how) { res.writeHead(404); return res.end(); }
  const st = got[how] = { bytes: 0, done: false };
  let owed = 0;
  req.on('error', () => {});
  req.on('data', c => {
    st.bytes += c.length; owed += c.length;
    if (how === 'stall' && st.bytes > MB) return req.pause();
    if (how === 'slow' && owed > MB) { owed = 0; req.pause(); setTimeout(() => req.resume(), 180); }
  });
  req.on('end', () => {
    st.done = true;
    if (how === 'mute') return;
    res.writeHead(200, { 'Content-Type': 'application/json' }); res.end('{"ok":true}');
  });
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const browser = await chromium.launch();
let failed = 0;
const ok = (name, pass, detail) => { if (!pass) failed++; console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${pass ? '' : ' :: ' + JSON.stringify(detail)}`); };
const run = async how => {
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window._xhrUploadForm === 'function');
  const r = await page.evaluate(async ([how, size, limit]) => {
    const fd = new FormData(); fd.append('file', new Blob([new Uint8Array(size)]), 'recording.mp4');
    const t0 = Date.now(); let said;
    try { said = (await window._xhrUploadForm('/up/' + how, fd, limit)).ok ? 'ok' : 'not ok'; } catch (e) { said = e.message; }
    return { said, ms: Date.now() - t0 };
  }, [how, SIZE, LIMIT]);
  return { ...r, ...got[how] };
};
const [slow, stall, mute] = await Promise.all(['slow', 'stall', 'mute'].map(run));
ok('a slow line that keeps moving is waited for, past the limit', slow.said === 'ok' && slow.done && slow.bytes > SIZE && slow.ms > LIMIT * 1.5, slow);
ok('a line that stops is given up', stall.said === 'timed out' && !stall.done, stall);
ok('a server that takes the file and never answers is given up', mute.said === 'timed out' && mute.done && mute.ms < 15000, mute);
await browser.close();
server.closeAllConnections(); server.close();
if (failed) { console.log(`${failed} failed`); process.exit(1); }
console.log('slow-upload-is-not-cut: all passed');
