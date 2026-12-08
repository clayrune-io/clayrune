// ── Background jobs: the one reader (MC-1236) ────────────────────────────────
// GET /api/background-jobs (mc/blueprints/job_view_routes.py), once for the
// whole page: the chat strip and the rows left in a thread draw from this cache.
// It renders nothing and changes nothing.
//
// The answer replaces the cache each time, so a job the server no longer knows
// (it restarted) is gone at the next successful read. A failed read keeps the
// last rows and marks them delayed.
//
// ES module: shared via `window.BackgroundJobs`.

const ACTIVE_MS = 2000;
const IDLE_MS = 5000;
const FAIL_MS = 15000;
const TIMEOUT_MS = 8000;

let rows = new Map();          // job_id -> row of a job that gets its own row
let covered = new Map();       // job_id -> row of a job a test flow stands for
let readAt = 0;
let status = 'loading';        // 'loading' | 'ok' | 'stale'
let timer = null;
let inflight = null;
const subs = new Set();

const hidden = () => document.visibilityState === 'hidden';
const running = (map, sessionId) =>
  [...map.values()].filter((r) => r.state === 'running' && (!sessionId || r.session_id === sessionId))
    .sort((a, b) => a.started_at - b.started_at);
const anyRunning = () => running(rows).length + running(covered).length > 0;

function apply(body) {
  rows = new Map(body.jobs.map((r) => [r.job_id, r]));
  covered = new Map((body.covered || []).map((r) => [r.job_id, r]));
}

function notify() {
  for (const cb of [...subs]) {
    try { cb(); } catch (e) { console.error('[background-jobs] subscriber failed', e); }
  }
}

function schedule(ms) {
  clearTimeout(timer);
  timer = hidden() ? null : setTimeout(refresh, ms);
}

export function refresh() {
  if (inflight) return inflight;
  inflight = (async () => {
    let wait = FAIL_MS;
    const abort = new AbortController();
    const cut = setTimeout(() => abort.abort(), TIMEOUT_MS);
    try {
      const base = typeof API_BASE === 'string' ? API_BASE : '';
      const res = await fetch(`${base}/api/background-jobs`, { cache: 'no-store', signal: abort.signal });
      const body = res.ok ? await res.json() : null;
      if (body && Array.isArray(body.jobs)) {
        apply(body);
        readAt = Date.now();
        status = 'ok';
        wait = anyRunning() ? ACTIVE_MS : IDLE_MS;
      } else status = 'stale';
    } catch (e) {
      status = 'stale';
      console.warn('[background-jobs] read failed', e?.message || e);
    } finally {
      clearTimeout(cut);
      inflight = null;
      schedule(wait);
      notify();
    }
  })();
  return inflight;
}

export const get = (jobId) => rows.get(jobId) || null;
export const isCovered = (jobId) => covered.has(jobId);
export const runningFor = (sessionId) => running(rows, sessionId);
export const coveredFor = (sessionId) => running(covered, sessionId);
export const all = () => [...rows.values()];
export const allCovered = () => [...covered.values()];
export const state = () => status;

/** Seconds on the row's clock now; the browser's clock is never compared to the server's. */
export const elapsed = (row) => (row.state === 'running' && readAt
  ? row.elapsed_seconds + (Date.now() - readAt) / 1000 : row.elapsed_seconds);

export function subscribe(cb) {
  subs.add(cb);
  if (!readAt && !timer) refresh();
  return () => subs.delete(cb);
}

const wake = () => { if (!hidden()) refresh(); };
for (const name of ['focus', 'pageshow', 'online']) window.addEventListener(name, wake);
document.addEventListener('visibilitychange', wake);

window.BackgroundJobs = { refresh, get, isCovered, coveredFor, runningFor, elapsed, state, subscribe };
