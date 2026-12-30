#!/usr/bin/env node
// Phone chat header collapsed to one line (static/js/mobile-chat-header.js).
// Real SPA; every API is a hermetic fixture. 390x844 and 1440x900.
import assert from 'node:assert/strict';
import { readFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '../..');
const assets = loadStaticJsCss(root);
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const projects = JSON.parse(readFileSync(resolve(root, 'tools/smoke/fixtures/projects.json'), 'utf8'));
const PID = projects[0].id, SID = 'hdr_sid', ORIGIN = 'http://mobile-header.smoke';
projects[0].project_path = '/smoke/header';   // without it there is no chat panel
projects[0].name = 'Mission Control';
const shots = resolve(root, '_scratch/mobile-header');
mkdirSync(shots, { recursive: true });

const AVATAR = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="#8b6fd6"/></svg>';
const CHILD = { session_id: 'c1', claude_session_id: 'nc1', name: 'Tilda', project_id: PID,
  project_name: 'Mission Control', state: 'working', steps: 17,
  started_at: new Date(Date.now() - 60000).toISOString() };

const browser = await chromium.launch();

async function open(width, height) {
  const page = await browser.newPage({ viewport: { width, height } });
  const errors = [], stops = [], conversions = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    if (url.origin !== ORIGIN) return route.abort();
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (assets[url.pathname]) {
      const [contentType, body] = assets[url.pathname];
      return route.fulfill({ contentType, body });
    }
    if (url.pathname === '/api/projects') return json(projects);
    if (url.pathname === '/api/config') return json({});
    if (url.pathname === '/api/local-auth/status') return json({ configured: true });
    if (url.pathname === '/api/characters') return json([]);
    if (url.pathname.startsWith('/api/avatars/')) return route.fulfill({ contentType: 'image/svg+xml', body: AVATAR });
    if (url.pathname.endsWith('/agent/stop')) { stops.push(route.request().postDataJSON()); return json({ ok: true }); }
    if (url.pathname.endsWith('/make-regular')) {
      conversions.push(route.request().postDataJSON());
      return json({ ok: true, can_make_regular: false, regular_chat_conversion: { trigger_type: 'schedule' } });
    }
    return route.abort();
  });
  await page.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  return { page, errors, stops, conversions };
}

async function openChat(page, status = 'idle') {
  await page.evaluate(({ pid, sid, status }) => {
    const now = new Date().toISOString();
    agentHistory.length = 0;
    agentHistory.push({ projectId: pid, sessionId: sid, projectName: 'x', task: 'header', status, startedAt: now });
    agentStatusCache[sid] = { projectId: pid, status, task: 'header', startedAt: now, claudeSessionId: 'native-hdr',
      provider: 'claude', pinnedModel: 'claude-opus-5-5',
      character: { agent_name: 'Dave', name: 'dave', avatar: 'fig:knight', scope: 'global' } };
    agentOutputBuffers[sid] = Array.from({ length: 40 }, (_, i) => `Line ${i + 1}: the refusal happened because my message started the turn.`);
    activeAgentTab[pid] = sid;
    conversationsCache[pid] = [{ claude_session_id: 'native-hdr', mc_session_id: sid, character: null, status, turns: 1, label: 'header', mtime: 1000 }];
    window.openProjectModal(pid);
    openConversation(pid, 'native-hdr', sid, true);   // 390px starts on the list
  }, { pid: PID, sid: SID, status });
  await page.waitForSelector(`#agent-output-${SID}`);
  await page.waitForTimeout(500);
}

const check = async (width, name, fn) => { await fn(); console.log(`PASS ${width}px ${name}`); };

try {
  // ── phone ────────────────────────────────────────────────────────────────
  {
    const { page, errors, stops } = await open(390, 844);
    await openChat(page);
    const modal = page.locator(`.modal-window[data-modal-id="${PID}"]`);
    const bar = modal.locator('.mch-bar');
    const header = modal.locator('.modal-header');
    const row = modal.locator('.agent-chat-statusrow');
    const banner = modal.locator('.children-running-notice');
    const top = () => modal.locator(`#agent-output-${SID}`).evaluate(el => el.getBoundingClientRect().top);
    const setStatus = status => page.evaluate(({ sid, status }) => {
      agentStatusCache[sid].status = status;
      updateAgentStatusUI(sid, status);
    }, { sid: SID, status });
    const composerOnScreen = () => modal.locator('.agent-chat-input').evaluate(el => {
      const r = el.getBoundingClientRect();
      return r.height > 0 && r.bottom <= window.innerHeight + 1;
    });
    const underComposer = () => modal.locator('.agent-chat').evaluate(c =>
      c.getBoundingClientRect().bottom - c.querySelector('.agent-chat-input').getBoundingClientRect().bottom);
    const oneLine = async () => {
      const box = await bar.boundingBox();
      assert.ok(box.height <= 46, `bar is ${box.height}px`);
      const mids = await bar.evaluate(b => [...b.querySelectorAll('.mch-title,.mch-status,.mch-avatar,.mch-model,.mch-bg,.mch-stop,.mch-back,.mch-close')]
        .filter(e => e.offsetParent).map(e => { const r = e.getBoundingClientRect(); return [r.top + r.height / 2, r.left, r.right]; }));
      for (const [mid, left, right] of mids) {
        assert.ok(Math.abs(mid - (box.y + box.height / 2)) <= 3, `item off the line: ${mid}`);
        assert.ok(left >= 0 && right <= 390, `item off screen: ${left}..${right}`);
      }
    };
    await page.evaluate(({ sid, child }) => paintChildrenRunning(sid, [child]), { sid: SID, child: CHILD });
    await page.waitForTimeout(300);

    await check(390, 'collapsed by default: one line, full header and banner hidden', async () => {
      assert.equal(await bar.count(), 1);
      await oneLine();
      for (const hidden of [header, row, banner]) assert.equal(await hidden.isVisible(), false);
      assert.equal(await bar.locator('.mch-title').innerText(), 'Mission Control');
      assert.equal(await bar.locator('.mch-glyph').innerText(), '✓');
      assert.equal(await bar.locator('.mch-model').innerText(), 'opus');
      assert.equal(await bar.locator('.mch-avatar img').count(), 1);
      assert.equal(await bar.locator('.mch-bg').innerText(), '⚙1');
      assert.equal(await bar.locator('.mch-stop').isVisible(), false, 'no Stop on a finished chat');
      assert.ok(await top() <= 52, `thread starts at ${await top()}px`);
      assert.equal(await composerOnScreen(), true);
      const gap = await underComposer();
      assert.ok(gap <= 17, `${gap}px of dead space under the composer`);
      await page.screenshot({ path: resolve(shots, 'phone-collapsed.png') });
    });

    await check(390, 'tap expands to the full layout, chevron collapses', async () => {
      const collapsedTop = await top();
      await bar.locator('.mch-expand').click();
      await page.waitForTimeout(300);
      assert.equal(await bar.count(), 0);
      for (const shown of [header, row, banner]) assert.equal(await shown.isVisible(), true);
      assert.equal(await row.locator('.btn-stop').isVisible(), true);
      assert.equal(await row.locator('.btn-chat-search').isVisible(), true);
      assert.equal(await header.locator('.project-browser-btn').isVisible(), true);
      assert.ok(await top() - collapsedTop >= 80, `only ${await top() - collapsedTop}px saved`);
      console.log(`     thread starts at ${Math.round(collapsedTop)}px collapsed, ${Math.round(await top())}px expanded`);
      assert.equal(await composerOnScreen(), true);
      await page.screenshot({ path: resolve(shots, 'phone-expanded.png') });
      await modal.locator('.mch-collapse').click();
      await page.waitForTimeout(300);
      assert.equal(await bar.count(), 1);
      assert.equal(await top(), collapsedTop);
    });

    await check(390, 'tap on empty header space collapses; controls do not', async () => {
      await bar.locator('.mch-expand').click();
      await modal.locator('.modal-menu-btn').click();
      assert.equal(await bar.count(), 0, 'the menu button keeps the header open');
      await row.locator('.agent-status-label').click();   // dismisses the menu only
      assert.equal(await bar.count(), 0);
      await row.locator('.agent-status-label').click();
      await page.waitForTimeout(200);
      assert.equal(await bar.count(), 1);
    });

    await check(390, 'running: Stop is on the line and stops the agent', async () => {
      await setStatus('running');
      await page.waitForTimeout(300);
      assert.equal(await bar.locator('.mch-glyph').innerText(), '▶');
      assert.equal(await bar.locator('.mch-stop').isVisible(), true);
      await oneLine();
      await page.screenshot({ path: resolve(shots, 'phone-collapsed-running.png') });
      await bar.locator('.mch-stop').click();
      await page.waitForTimeout(400);
      assert.equal(stops.length, 1);
      assert.equal(stops[0].session_id, SID);
    });

    await check(390, 'worst case stays one line: long name, question, 3 children, open fence', async () => {
      await modal.locator('.name-edit').evaluate(i => { i.value = 'Mission Control long project name that cannot fit'; });
      await page.evaluate(({ sid, child }) => {
        document.querySelector('.agent-chat-statusrow').insertAdjacentHTML('beforeend', '<span class="provider-badge attend-pill attended">Allowed</span>');
        paintChildrenRunning(sid, [child, { ...child, session_id: 'c2', state: 'asking' }, { ...child, session_id: 'c3' }]);
      }, { sid: SID, child: CHILD });
      await page.waitForTimeout(300);
      await oneLine();
      assert.equal(await bar.locator('.mch-bg').innerText(), '?3');
      assert.equal(await bar.locator('.mch-unlocked').isVisible(), true);
      assert.equal(await bar.locator('.mch-title').evaluate(t => t.scrollWidth > t.clientWidth), true, 'title truncates');
      assert.ok((await bar.locator('.mch-title').boundingBox()).width >= 40, 'title still readable');
      await page.screenshot({ path: resolve(shots, 'phone-collapsed-worst.png'), clip: { x: 0, y: 0, width: 390, height: 90 } });
    });

    await check(390, 'one bar after rebuilds; banner gone removes the ticker', async () => {
      for (let i = 0; i < 3; i++) await page.evaluate(pid => refreshModalById(pid), PID);
      await page.evaluate(sid => paintChildrenRunning(sid, []), SID);
      await page.waitForTimeout(300);
      assert.equal(await bar.count(), 1);
      assert.equal(await bar.locator('.mch-bg').isVisible(), false);
      assert.equal(await composerOnScreen(), true);
    });

    await check(390, 'another tab keeps the full header', async () => {
      await page.evaluate(pid => switchModalTab(pid, 'backlog'), PID);
      await page.waitForTimeout(300);
      assert.equal(await header.isVisible(), true);
      assert.equal(await bar.count(), 0);
      assert.equal(await modal.locator('.mch-collapse').count(), 0);
      await page.evaluate(pid => switchModalTab(pid, 'agent'), PID);
      await page.waitForTimeout(300);
      assert.equal(await bar.count(), 1);
    });

    await check(390, 'the choice survives a reload', async () => {
      for (const [want, tap] of [['expanded', () => bar.locator('.mch-expand').click()],
        ['collapsed', () => modal.locator('.mch-collapse').click()]]) {
        await tap();
        await page.reload({ waitUntil: 'domcontentloaded' });
        await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
        await openChat(page);
        assert.equal(await page.evaluate(() => localStorage.getItem('mc_chat_header')), want);
        assert.equal(await bar.count(), want === 'collapsed' ? 1 : 0);
        assert.equal(await header.isVisible(), want === 'expanded');
      }
    });

    await check(390, 'Close on the line closes the chat', async () => {
      await bar.locator('.mch-close').click();
      await page.waitForTimeout(300);
      assert.equal(await modal.count(), 0);
    });
    assert.deepEqual(errors.filter(m => !/cdn\.jsdelivr\.net/.test(m)), []);
    console.log('PASS 390px no page errors');
    await page.close();
  }

  // ── desktop ──────────────────────────────────────────────────────────────
  {
    const { page, errors } = await open(1440, 900);
    await openChat(page, 'running');
    const modal = page.locator(`.modal-window[data-modal-id="${PID}"]`);
    await page.evaluate(({ sid, child }) => paintChildrenRunning(sid, [child]), { sid: SID, child: CHILD });
    await page.waitForTimeout(300);
    await check(1440, 'desktop is untouched', async () => {
      assert.equal(await modal.locator('.mch-bar, .mch-collapse').count(), 0);
      assert.equal(await modal.evaluate(w => w.classList.contains('mch-collapsed')), false);
      for (const sel of ['.modal-header', '.agent-chat-statusrow', '.children-running-notice', '.agent-chat-statusrow .btn-stop']) {
        assert.equal(await modal.locator(sel).isVisible(), true, sel);
      }
      await modal.locator('.agent-status-label').click();
      assert.equal(await page.evaluate(() => localStorage.getItem('mc_chat_header')), null);
      await page.screenshot({ path: resolve(shots, 'desktop.png') });
    });
    await check(1440, 'narrowing the window collapses, widening restores', async () => {
      // The panel picks its phone or desktop shape when it is next rebuilt.
      await page.setViewportSize({ width: 800, height: 900 });
      await page.evaluate(pid => refreshModalById(pid), PID);
      await page.waitForTimeout(500);
      assert.equal(await modal.locator('.mch-bar').count(), 1);
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.evaluate(pid => refreshModalById(pid), PID);
      await page.waitForTimeout(500);
      assert.equal(await modal.locator('.mch-bar').count(), 0);
      assert.equal(await modal.locator('.modal-header').isVisible(), true);
    });
    assert.deepEqual(errors.filter(m => !/cdn\.jsdelivr\.net/.test(m)), []);
    console.log('PASS 1440px no page errors');
    await page.close();
  }
  for (const width of [390, 1440]) {
    const { page, conversions } = await open(width, 900);
    await openChat(page);
    await check(width, 'guarded chat conversion asks for the dashboard passcode', async () => {
      await page.evaluate(({ pid, sid }) => {
        Object.assign(agentStatusCache[sid], { triggerType: 'schedule', canMakeRegular: true });
        refreshModalById(pid);
      }, { pid: PID, sid: SID });
      const action = page.getByRole('button', { name: 'Make this a regular chat' });
      // A real button, not the 10px badge it first shipped as.
      const look = await action.evaluate(el => {
        const c = getComputedStyle(el), r = el.getBoundingClientRect();
        return { font: parseFloat(c.fontSize), bg: c.backgroundColor, height: r.height, right: r.right };
      });
      assert.ok(look.font >= 14 && look.height >= (width < 960 ? 44 : 36), JSON.stringify(look));
      assert.equal(look.bg, 'rgb(245, 158, 11)');
      assert.ok(look.right <= width, JSON.stringify(look));
      await page.screenshot({ path: resolve(shots, `regular-chat-${width}.png`) });
      await action.click();
      const passcode = page.locator('input[id^="hp-passcode-"]');
      await passcode.waitFor({ state: 'visible' });
      assert.equal(conversions.length, 0);
      await passcode.fill('fixture-passcode');
      await page.getByRole('button', { name: 'Confirm', exact: true }).click();
      await page.getByText('Converted from scheduled run', { exact: true }).waitFor({ state: 'visible' });
      assert.equal(await action.count(), 0);
      assert.deepEqual(conversions, [{ passcode: 'fixture-passcode' }]);
      assert.equal(await passcode.count(), 0);
    });
    await page.close();
  }
  console.log('ALL PASS (mobile chat header, 390 and 1440)');
} finally {
  await browser.close();
}
