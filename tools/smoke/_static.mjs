// Shared static loader for the smoke harnesses' fake servers.
//
// The harnesses serve the SPA from memory (Playwright route.fulfill or a bare
// http server), so they must preload every file the page can request. They used
// to do this with a FLAT readdirSync of static/js and static/css, which 404s
// silently on any module in a subfolder (static/js/learn-lessons/). This walks
// both trees recursively so a new subfolder needs no harness edit.
//
// Usage:  Object.assign(STATIC, loadStaticJsCss(REPO_ROOT));
// Returns { '/static/js/a/b.js': [contentType, utf8Body], ... } — the same
// shape the harnesses already build by hand.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';

const TYPES = {
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

// For a stand-in page that loads browser-pane.js by itself: the pane asks
// live-connections.js for its connection, and that one reads these globals of
// index.html. Put it before the pane's own script tag; the page's route has to
// serve live-connections.js.
export const LIVE_CONNECTIONS = `<script>var openModals = new Map(), focusedModalId = null, agentEventSources = {}, activeAgentTab = {}, splitAgentTab = {}, _sendInFlight = {};</script>
    <script type="module" src="/static/js/live-connections.js"></script>`;

function walk(dir, urlPrefix, ext, out) {
  for (const ent of readdirSync(dir, { withFileTypes: true })) {
    if (ent.isDirectory()) walk(resolve(dir, ent.name), `${urlPrefix}/${ent.name}`, ext, out);
    else if (ent.name.endsWith(ext)) out[`${urlPrefix}/${ent.name}`] = [TYPES[ext], readFileSync(resolve(dir, ent.name), 'utf8')];
  }
  return out;
}

// Production loads the Desk on first use. Most Desk smokes start with an
// already-loaded Desk, so append an await to the mock loader by default.
// Top-level await does not hold DOMContentLoaded, so tests still wait for
// deskLoaded(page). Tests of loading itself use { lazyDesk: true }.
export function loadStaticJsCss(repoRoot, { isolateConnectScreens = false, lazyDesk = false } = {}) {
  const out = {};
  walk(resolve(repoRoot, 'static', 'js'), '/static/js', '.js', out);
  walk(resolve(repoRoot, 'static', 'css'), '/static/css', '.css', out);
  // The marks on Connections cards (static/desk-icons/): SVG as text, the one PNG as bytes.
  const icons = resolve(repoRoot, 'static', 'desk-icons');
  if (existsSync(icons)) for (const f of readdirSync(icons)) {
    if (f.endsWith('.svg')) out[`/static/desk-icons/${f}`] = ['image/svg+xml', readFileSync(resolve(icons, f), 'utf8')];
    else if (f.endsWith('.png')) out[`/static/desk-icons/${f}`] = ['image/png', readFileSync(resolve(icons, f))];
  }
  // Unit harnesses provide their own navigation/destination fixtures. Production
  // activation belongs to the end-to-end simplify harness, which does not opt out.
  if (isolateConnectScreens) for (const name of ['account-step', 'options-step', 'integration']) {
    out[`/static/js/desk-v1-connect-${name}.js`] = [TYPES['.js'], ''];
  }
  const loader = out['/static/js/desk-load.js'];
  if (loader && !lazyDesk) loader[1] += '\nawait window.DeskLoad.ready();\n';
  return out;
}

// Resolves once the whole Desk has loaded (DeskLoad.isLoaded(): the entry has
// imported every script and stylesheet). Call it after EVERY page.goto and
// page.reload of the dashboard, before reading any window.DeskV1* global or
// opening the Desk: navigation resolves at DOMContentLoaded, which the background
// load does not hold. The smokes that test the loading itself do not call this.
export function deskLoaded(page) {
  // Kick off the load on any harness that has not already requested it.
  return page.waitForFunction(() => {
    if (!window.DeskLoad) return false;
    if (!window.__deskLoadKicked) { window.__deskLoadKicked = true; window.DeskLoad.ready().catch(() => {}); }
    return window.DeskLoad.isLoaded();
  }, null, { timeout: 30000 });
}
