// The pane's session/profile menu on a phone: ⋮ → "Profile: main" (Ron,
// 2026-12-07: "does nothing"). The menu waited on /api/browser/profiles before
// drawing anything, and that request took 56-68s on a box with 31 profiles.
//
// Real index.html + real static JS, touch-emulated Pixel 7, stubbed API (no
// server, no Chromium session, no saved profile is touched). The profile list is
// HELD so the menu has to work without it, then released with 30 logins.
//
// RUN: node tools/smoke/browser-pane-mobile-sessmenu.mjs   (exit 0 = all pass)
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(import.meta.dirname, '../..');
const files = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const shots = resolve(root, '_scratch/sessmenu');
mkdirSync(shots, { recursive: true });
const project = { id: 'mc', name: 'Fixture project', status: 'active', domain: 'general',
  project_path: '/smoke', activity_log: [], backlog: [], display_order: 0 };
const saved = Array.from({ length: 30 }, (_, i) => ({ name: `login-${String(i).padStart(2, '0')}`,
  size_mb: i ? 12.5 : null, in_use_by: null }));

const fails = [];
const check = (cond, good, bad) => {
  if (cond) console.log(`PASS ${good}`);
  else { fails.push(bad); console.log(`FAIL ${bad}`); }
};

const browser = await chromium.launch({ headless: true });

async function openPane(options) {
  const page = await browser.newPage(options);
  let release;
  const held = new Promise(r => { release = r; });
  await page.route('**/*', async route => {
    const path = new URL(route.request().url()).pathname;
    const json = body => route.fulfill({ json: body });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (path === '/api/projects') return json([project]);
    if (path === '/api/local-auth/status') return json({ configured: true, authed: true });
    if (path === '/api/update-ping/status') return json({ disclosed: true });
    if (path === '/api/project/mc/browser/status') return json({ sessions: [{
      session_id: 'pane-one', status: 'running', profile: 'main', url: 'about:blank' }] });
    if (path === '/api/browser/profiles') {
      await held;
      return json({ profiles: [{ name: 'main', size_mb: 1300, in_use_by: 'pane-one' }, ...saved] });
    }
    if (path === '/api/browser/agent-read') return json({ profiles: {}, unattended_operate_enabled: false });
    if (path === '/api/browser/stream') return route.fulfill({ contentType: 'text/event-stream', body: ': ping\n\n' });
    if (path.endsWith('/conversations')) return json([]);
    return path.startsWith('/api/') ? json({}) : route.abort();
  });
  await page.goto('http://mc.smoke.test', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.openBrowserPane === 'function' &&
    typeof window.bpSessionGrantEdit === 'function' && typeof window.humanProofFetch === 'function');
  await page.waitForFunction(() => allProjects.some(p => p.id === 'mc'));
  await page.evaluate(() => { openProjectModal('mc'); return window.openBrowserPane(null, 'mc', 'pane-one'); });
  await page.waitForSelector('#mc-browser-pane');
  return { page, release };
}

// Is the element the thing a finger at its centre would actually hit?
const tappable = locator => locator.evaluate(el => {
  const r = el.getBoundingClientRect();
  const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return r.width > 0 && r.height > 0 && (el === top || el.contains(top));
});

const geometry = page => page.evaluate(() => {
  const q = s => document.querySelector(`#mc-browser-pane ${s}`)?.getBoundingClientRect();
  const m = document.querySelector('#mc-browser-pane [data-bp="sessmenu"]');
  const r = m.getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right,
    barBottom: q('[data-bp="bar"]').bottom, bbarTop: q('[data-bp="bbar"]')?.top,
    paneBottom: document.getElementById('mc-browser-pane').getBoundingClientRect().bottom,
    width: innerWidth, scrollH: m.scrollHeight, clientH: m.clientHeight };
});

try {
  // ── phone ──
  {
    const { page, release } = await openPane({ ...devices['Pixel 7'] });
    const pane = page.locator('#mc-browser-pane');
    const menu = pane.locator('[data-bp="sessmenu"]');
    const openMenu = async () => {
      await pane.locator('[data-bp="menu"]').tap();
      await pane.locator('[data-bp="mm-profile"]').tap();
    };
    await openMenu();
    const allow = menu.getByRole('button', { name: 'Allow a chat' }).first();
    const early = await allow.waitFor({ timeout: 2000 }).then(() => true, () => false);
    await page.screenshot({ path: resolve(shots, 'phone-1-list-pending.png') });
    check(early && await tappable(allow),
      'phone: "Allow a chat" is on screen and tappable while the profile list is still loading',
      'phone: nothing usable 2s after tapping Profile while the profile list is still loading');
    check(early && /Loading saved logins/.test(await menu.innerText()),
      'phone: the pending saved logins say so', 'phone: no loading line for the saved logins');

    release();
    const listed = await menu.locator('[data-prof]').first().waitFor({ timeout: 5000 }).then(() => true, () => false);
    check(listed && await menu.locator('[data-prof]').count() === 30,
      'phone: all 30 saved logins fill in', 'phone: saved logins did not fill in');
    const g = await geometry(page);
    await page.screenshot({ path: resolve(shots, 'phone-2-listed.png') });
    check(g.top >= g.barBottom && g.bottom <= g.bbarTop && g.left >= 0 && g.right <= g.width,
      `phone: menu sits between the address bar and the bottom bar (${Math.round(g.top)}..${Math.round(g.bottom)})`,
      `phone: menu spills out of the page area ${JSON.stringify(g)}`);
    const name = menu.locator('[data-prof="login-01"] > span').nth(1);
    check(await name.evaluate(el => el.clientWidth > 0 && el.scrollWidth <= el.clientWidth),
      'phone: a saved login name is readable in full', 'phone: saved login name is truncated by its chips');
    const heights = await menu.locator('button').evaluateAll(bs => bs.map(b => b.getBoundingClientRect().height));
    check(heights.length > 0 && Math.min(...heights) >= 32,
      'phone: every chip is at least 32px tall', `phone: chips are ${Math.min(...heights)}px tall`);

    // Real finger swipes, not scrollTop=: proves touch scrolling is not blocked.
    const cdp = await page.context().newCDPSession(page);
    const touch = (type, y) => cdp.send('Input.dispatchTouchEvent',
      { type, touchPoints: y === undefined ? [] : [{ x: 40, y }] });
    const last = menu.locator('[data-newprof]');
    for (let i = 0; i < 20 && await menu.count() && !await tappable(last); i++) {
      await touch('touchStart', 700);
      for (let y = 670; y >= 200; y -= 30) await touch('touchMove', y);
      await touch('touchEnd');
      await page.waitForTimeout(150);
    }
    await page.screenshot({ path: resolve(shots, 'phone-3-scrolled.png') });
    check(await menu.count() === 1 && await tappable(last),
      'phone: swiping reaches the last row (New signed-in browser)', 'phone: the end of the list is unreachable');

    await pane.locator('[data-bp="screen"]').tap({ position: { x: 20, y: 20 }, timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(200);
    check(await menu.count() === 0, 'phone: tapping the page above the sheet closes it',
      'phone: tapping the page leaves the menu open (or no page is left to tap)');
    if (await menu.count()) await menu.evaluate(el => el.remove());

    await openMenu();
    await allow.tap();
    const proof = page.locator('[data-modal-id^="__human-proof-"]');
    const asked = await proof.waitFor({ timeout: 5000 }).then(() => true, () => false);
    check(asked && await tappable(proof.getByRole('button', { name: 'Confirm', exact: true })),
      'phone: "Allow a chat" opens the passcode prompt above the pane', 'phone: passcode prompt missing or covered');
    await page.close();
  }

  // ── desktop: same menu, same long list ──
  {
    const { page, release } = await openPane({ viewport: { width: 1280, height: 844 } });
    release();
    await page.locator('#mc-browser-pane [data-bp="sessions"]').click();
    await page.locator('#mc-browser-pane [data-bp="sessmenu"] [data-prof]').first().waitFor();
    const g = await geometry(page);
    await page.screenshot({ path: resolve(shots, 'desktop.png') });
    check(g.bottom <= g.paneBottom && g.scrollH > g.clientH,
      'desktop: menu stays inside the pane and scrolls', `desktop: menu is clipped by the pane ${JSON.stringify(g)}`);
    await page.close();
  }
} finally {
  await browser.close();
}

console.log(fails.length ? `\n${fails.length} FAILED` : '\nALL PASS');
process.exit(fails.length ? 1 : 0);
