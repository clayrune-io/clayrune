// A stand-in dashboard server that holds live streams open, over real HTTP/1.1,
// so that the browser's own limit of six connections applies (Playwright routes
// have no such limit).
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { loadStaticJsCss } from './_static.mjs';

const HOLD = /\/(agent\/stream|terminal\/stream|browser\/stream|browser\/frames|beacon\/stream|bus\/stream)$/;

const project = i => ({
  id: 'p' + i, name: 'P' + i, status: 'active', domain: 'general', emoji: '', description: '', summary: '',
  current_task: 'Idle', next_action: '', blocked: false, blocked_reason: null, activity_log: [], backlog: [],
  project_path: '/x/p' + i, last_updated: '2026-12-21T00:00:00Z', last_updated_relative: 'today', last_completed: null,
  live_agent: { session_id: 's' + i, status: 'running', task: 'a task' }, display_order: i, provider: 'claude', use_streaming_agent: true,
});

export async function liveServer(root, { chats, host = '127.0.0.1' }) {
  const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
  const files = loadStaticJsCss(root, { lazyDesk: true });
  const live = new Map();        // response -> 'agent/stream s0'
  const got = [];                // {at, what}
  const lines = {};              // session id -> how many lines its chat has
  const mute = { path: null };   // requests to this path get no answer
  const refuse = { path: null }; // requests to this path get a 500
  const peak = { n: 0 };
  const server = createServer((req, res) => {
    const url = new URL(req.url, 'http://x');
    const path = url.pathname;
    if (HOLD.test(path)) {
      const binary = path.endsWith('/frames');
      res.writeHead(200, { 'Content-Type': binary ? 'application/x-clayrune-frames' : 'text/event-stream', 'Cache-Control': 'no-cache' });
      res.write(binary ? Buffer.from('CRF1') : 'data: {"type":"heartbeat"}\n\n');
      const beat = setInterval(() => { if (!binary) res.write('data: {"type":"heartbeat"}\n\n'); }, 5000);
      live.set(res, `${path.replace(/^.*\/(\w+\/\w+)$/, '$1')} ${url.searchParams.get('session') || ''}`.trim());
      peak.n = Math.max(peak.n, live.size);
      req.on('close', () => { clearInterval(beat); live.delete(res); });
      return;
    }
    if (path === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); return res.end(index); }
    if (files[path]) { res.writeHead(200, { 'Content-Type': files[path][0] }); return res.end(files[path][1]); }
    let raw = '';
    req.on('data', c => { raw += c; });
    req.on('end', () => {
      got.push({ at: Date.now(), what: `${req.method} ${path}`, raw });
      if (mute.path && path.endsWith(mute.path)) return;
      const json = (body, status = 200) => { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(body)); };
      if (refuse.path && path.endsWith(refuse.path)) return json({ error: 'it broke' }, 500);
      const i = path.match(/^\/api\/project\/p(\d+)\//)?.[1];
      if (path === '/api/projects') return json(Array.from({ length: chats }, (_, k) => project(k)));
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path === '/api/system/heartbeat') return json({ ok: true, started_at: 'A', pid: 1 });
      if (path === '/api/popout/claim') return json({ ok: true, existing: false, count: 1, max: 4 });
      if (path === '/api/characters' || path.endsWith('/agent/log')) return json([]);
      if (path.endsWith('/conversations')) return json([{ claude_session_id: 'c' + i, mc_session_id: 's' + i, character: null,
        mtime: 1000, ts_relative: 'now', status: 'running', turns: 1, label: 'a task', first_user: 'a task', last_user: 'a task' }]);
      if (path.endsWith('/agent/status')) return json({ sessions: [{ session_id: 's' + i, claude_session_id: 'c' + i, status: 'running',
        task: 'a task', log_lines: ['> a task', ...Array.from({ length: lines['s' + i] || 1 }, (_, k) => 'working ' + k)],
        started_at: '2026-12-21T10:00:00Z', process_alive: true, provider: 'claude' }] });
      if (/\/(stop|send|stdin|release|resize|delete|presence)$/.test(path)) return json({ ok: true });
      json({ error: 'not in this stand-in' }, 404);
    });
  });
  await new Promise(r => server.listen(0, host, r));
  return {
    port: server.address().port, live, got, lines, mute, refuse, peak,
    names: () => [...live.values()].sort(),
    close: () => { server.closeAllConnections(); server.close(); },
  };
}

export const until = async (fn, ms) => {
  for (const end = Date.now() + ms; Date.now() < end; await new Promise(r => setTimeout(r, 50))) if (await fn()) return true;
  return false;
};
