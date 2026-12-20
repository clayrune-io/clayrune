#!/usr/bin/env node
// Quick-reply chips above the chat composers (backlog bd2c43d4). The real SPA,
// served from memory with a stateful fake API. Per layout (1440 three-pane,
// 1440 split, 390 phone, 900 explicit-height): one thin row above every
// composer with Send still on screen; tap sends; long-press / right-click only
// inserts; "+" overflow; survives refreshModal and a reload. Then the editors:
// project menu dialog, "Save as quick reply" (both choices), Settings > Floor defaults.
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
const PID = projects[0].id, SID = 'qr_sid', TWO = 'qr_sid_two', ORIGIN = 'http://quick-replies.smoke';
projects[0].project_path = '/smoke/qr';
const shots = resolve(root, '_scratch/quick-replies');
mkdirSync(shots, { recursive: true });

const DEFAULTS = ['Explain what you did - briefly', 'Simplify it for me', 'Continue', "What's blocking you?"];

const LAYOUTS = [
  { name: '1440-3pane', width: 1440, height: 900, three: true },
  { name: '1440-split', width: 1440, height: 900, three: true, split: true },
  { name: '900-explicit', width: 900, height: 800, three: false },
  { name: '390-phone', width: 390, height: 844, three: false, touch: true },
];

const failures = [];
let passed = 0;
const browser = await chromium.launch();

async function open(layout) {
  const { width, height, touch } = layout;
  const ctx = await browser.newContext({ viewport: { width, height }, hasTouch: !!touch });
  const page = await ctx.newPage();
  page.setDefaultTimeout(15000);
  const api = {
    global: DEFAULTS.slice(), project: [], hidden: [],
    sends: [], dispatches: [], projectPuts: [], configPuts: [], errors: [],
  };
  page.on('pageerror', e => api.errors.push(e.message));
  await page.addInitScript(() => {
    localStorage.setItem('walkthrough_done', '1');
    window.EventSource = class { constructor(url) { this.url = url; } close() {} };
  });
  await page.route('**/*', route => {
    const req = route.request();
    const url = new URL(req.url());
    const json = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    if (req.url().startsWith('https://cdn.jsdelivr.net/npm/mermaid@')) {
      return route.fulfill({ contentType: 'text/javascript', body: 'export default {initialize(){},async run(){}};' });
    }
    if (url.origin !== ORIGIN) return route.abort();
    if (url.pathname === '/')return route.fulfill({ contentType: 'text/html', body: index });
    if (assets[url.pathname]) {
      const [contentType, body] = assets[url.pathname];
      return route.fulfill({ contentType, body });
    }
    if (url.pathname === '/api/projects') return json(projects);
    if (url.pathname === '/api/characters') return json([]);
    if (url.pathname === '/api/local-auth/status') return json({ configured: true });
    if (url.pathname === '/api/config') {
      if (req.method() === 'PUT') {
        const body = req.postDataJSON();
        api.configPuts.push(body);
        if (body.quick_replies) api.global = body.quick_replies;
        return json({ ok: true, updated: ['quick_replies'], rejected: [] });
      }
      return json({ quick_replies: api.global, user_name: 'Sam' });
    }
    if (/^\/api\/project\/[^/]+\/quick-replies$/.test(url.pathname)) {
      if (req.method() === 'PUT') {
        const body = req.postDataJSON();
        api.projectPuts.push(body);
        if (body.project) api.project = body.project;
        if (body.hidden) api.hidden = body.hidden;
      }
      return json({ global: api.global, project: api.project, hidden: api.hidden });
    }
    if (url.pathname.endsWith('/agent/send')) {
      api.sends.push(req.postDataJSON());
      return json({ ok: true, session_id: req.postDataJSON().session_id });
    }
    if (url.pathname.endsWith('/agent/dispatch')) {
      api.dispatches.push(req.postDataJSON());
      return json({ ok: true, session_id: 'qr_dispatched' });
    }
    return route.abort();
  });
  await page.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded' });
  return { ctx, page, api };
}

async function openChat(page, split) {
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(({ pid, sid, two, split }) => {
    const add = (id, label, lines) => {
      agentHistory.push({ projectId: pid, sessionId: id, projectName: 'x', task: label, status: 'idle', startedAt: new Date().toISOString() });
      agentStatusCache[id] = { projectId: pid, status: 'idle', task: label, startedAt: new Date().toISOString(), claudeSessionId: `native-${id}` };
      agentOutputBuffers[id] = lines;
    };
    if (split) { add(two, 'beside', ['The other chat.']); splitAgentTab[pid] = two; }
    add(sid, 'chips', [...Array.from({ length: 60 }, (_, i) => `Progress note ${i + 1}.`),
      '> Sam: Run the whole suite again', 'Done.']);
    activeAgentTab[pid] = sid;
    conversationsCache[pid] = [{ claude_session_id: `native-${sid}`, mc_session_id: sid, character: null, status: 'idle', turns: 1, label: 'chips', mtime: 1000 }];
    window.openProjectModal(pid);
    openConversation(pid, `native-${sid}`, sid, true);
  }, { pid: PID, sid: SID, two: TWO, split: !!split });
  await page.locator(`#agent-followup-${SID}`).waitFor();
}

const modalOf = page => page.locator(`.modal-window[data-modal-id="${PID}"]`);
const rowOf = (page, target) => modalOf(page).locator(`.qr-row[data-target="${target}"]`);
const chipsOf = (page, target) => rowOf(page, target).locator('.qr-chip');

const measure = (page, target) => page.evaluate((target) => {
  const row = document.querySelector(`.qr-row[data-target="${target}"]`);
  const area = document.getElementById(target);
  const composer = area.closest('.agent-chat-input-row, .agent-input-row');
  const r = row.getBoundingClientRect(), c = composer.getBoundingClientRect();
  const strip = row.querySelector('.qr-strip');
  const send = [...composer.closest('.modal-window').querySelectorAll('button[onclick^="sendFollowup"], button[onclick^="dispatchAgent"]')]
    .find(b => b.offsetParent && composer.contains(b));
  const s = send && send.getBoundingClientRect();
  return {
    height: Math.round(r.height), aboveComposer: r.bottom <= c.top + 1,
    inView: r.top >= 0 && r.right <= window.innerWidth + 1 && c.bottom <= window.innerHeight + 1,
    scrollable: strip.scrollWidth > strip.clientWidth + 1,
    sendOk: !s || (s.bottom <= window.innerHeight + 1 && send.contains(document.elementFromPoint(s.x + s.width / 2, s.y + s.height / 2))),
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
  };
}, target);

async function longPress(page, locator, touch) {
  await locator.scrollIntoViewIfNeeded();
  const box = await locator.boundingBox();
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  if (touch) {
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    await page.waitForTimeout(800);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await cdp.detach();
  } else {
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.waitForTimeout(700);
    await page.mouse.up();
  }
  await page.waitForTimeout(200);
}

const until = async (what, fn) => {
  for (let i = 0; i < 80; i++) {
    if (await fn()) return;
    await new Promise(r => setTimeout(r, 100));
  }
  throw new Error(`timed out waiting for ${what}`);
};

async function check(name, fn) {
  try { await fn(); passed++; console.log(`PASS ${name}`); }
  catch (e) {
    const line = String(e.message || e).split('\n').slice(0, 4).join(' | ');
    failures.push(`${name}: ${line}`);
    console.log(`FAIL ${name}: ${line}`);
  }
}

try {
  for (const layout of LAYOUTS) {
    const { name, three, touch, split } = layout;
    const { ctx, page, api } = await open(layout);
    const target = `agent-followup-${SID}`;
    const box = page.locator(`#${target}`);
    const tap = loc => (touch ? loc.tap() : loc.click());
    await check(`${name} row above the composer, Send still on screen`, async () => {
      await openChat(page, split);
      assert.equal(await modalOf(page).locator('.agent-panel.agent-3pane').count(), three ? 1 : 0, 'layout');
      assert.equal(await modalOf(page).locator('.agent-main.split').count(), split ? 1 : 0, 'split');
      await rowOf(page, target).waitFor();
      assert.deepEqual(await chipsOf(page, target).allTextContents(), DEFAULTS);
      assert.equal(await modalOf(page).locator('.qr-row').count(), split ? 2 : 1, 'one row per composer');
      if (split) assert.deepEqual(await chipsOf(page, `agent-followup-${TWO}`).allTextContents(), DEFAULTS);
      await box.fill('half-typed draft');
      await page.waitForTimeout(500);
      const m = await measure(page, target);
      console.log(`     ${name}: row ${m.height}px, scrolls sideways: ${m.scrollable}`);
      assert.ok(m.height <= 40, `row is ${m.height}px`);
      assert.equal(m.aboveComposer, true, 'row sits above the composer');
      assert.equal(m.inView, true, 'row and composer inside the viewport');
      assert.equal(m.sendOk, true, 'Send visible and not covered');
      assert.ok(m.pageOverflow <= 0, `page scrolls sideways by ${m.pageOverflow}px`);
      if (touch) assert.equal(m.scrollable, true, 'phone row scrolls horizontally');
      const more = await rowOf(page, target).locator('.qr-more').boundingBox();
      assert.ok(more.x + more.width <= layout.width, '"+" is on screen without scrolling the row');
      await page.screenshot({ path: resolve(shots, `${name}.png`) });
    });

    await check(`${name} tap sends the chip text, draft stays`, async () => {
      await tap(chipsOf(page, target).filter({ hasText: 'Continue' }));
      await until('the send', () => api.sends.length === 1);
      assert.equal(api.sends[0].message, 'Continue');
      assert.equal(api.sends[0].session_id, SID);
      assert.equal(await box.inputValue(), 'half-typed draft');
      await until('the echo', async () => (await modalOf(page).locator(`#agent-output-${SID} .agent-line-prompt`).filter({ hasText: '> Continue' }).count()) > 0);
    });

    await check(`${name} long-press inserts and does not send`, async () => {
      await box.fill('');
      const before = api.sends.length;
      await longPress(page, chipsOf(page, target).filter({ hasText: 'Simplify it for me' }), touch);
      assert.equal(await box.inputValue(), 'Simplify it for me');
      assert.equal(api.sends.length, before);
    });

    await check(`${name} right-click inserts after the draft`, async () => {
      await box.fill('Also:');
      const before = api.sends.length;
      await chipsOf(page, target).filter({ hasText: 'Continue' }).click({ button: 'right' });
      await page.waitForTimeout(200);
      assert.equal(await box.inputValue(), 'Also: Continue');
      assert.equal(api.sends.length, before);
    });

    await check(`${name} survives refreshModal`, async () => {
      await page.evaluate(() => { refreshModal(); refreshModal(); });
      await page.waitForTimeout(400);
      assert.equal(await modalOf(page).locator('.qr-row').count(), split ? 2 : 1);
      assert.deepEqual(await chipsOf(page, target).allTextContents(), DEFAULTS);
      assert.equal((await measure(page, target)).sendOk, true);
    });

    await check(`${name} survives a reload, "+" holds the overflow`, async () => {
      api.project = ['Run the smokes', 'Commit it', 'Write the journal', 'Show me a screenshot'];
      await page.reload({ waitUntil: 'domcontentloaded' });
      await openChat(page, split);
      await rowOf(page, target).waitFor();
      assert.equal(await chipsOf(page, target).count(), 6);
      const fully = await rowOf(page, target).locator('.qr-strip').evaluate(strip => {
        const view = strip.getBoundingClientRect();
        return [...strip.children].filter(c => {
          const r = c.getBoundingClientRect();
          return r.left >= view.left - 1 && r.right <= view.right + 1;
        }).map(c => c.textContent);
      });
      await tap(rowOf(page, target).locator('.qr-more'));
      const menu = page.locator('.qr-menu');
      await menu.waitFor();
      // The menu holds what the row does not show in full: clipped, then past the cap.
      const all = [...DEFAULTS, ...api.project];
      assert.deepEqual(await menu.locator('.qr-chip').allTextContents(), all.filter(t => !fully.includes(t)));
      await page.screenshot({ path: resolve(shots, `${name}-more.png`) });
      const before = api.sends.length;
      await tap(menu.locator('.qr-chip').filter({ hasText: 'Write the journal' }));
      await until('the overflow send', () => api.sends.length === before + 1);
      assert.equal(api.sends[before].message, 'Write the journal');
      assert.equal(await menu.count(), 0, 'menu closed');
    });

    await check(`${name} new-chat composer: chips dispatch, draft stays`, async () => {
      await page.evaluate(pid => window.newAgentTab(pid), PID);
      const task = `agent-task-${PID}`;
      await rowOf(page, task).waitFor();
      await page.locator(`#${task}`).fill('my own idea');
      const m = await measure(page, task);
      assert.ok(m.height <= 40, `row is ${m.height}px`);
      assert.equal(m.inView, true, 'row and composer inside the viewport');
      await page.screenshot({ path: resolve(shots, `${name}-new-chat.png`) });
      await tap(chipsOf(page, task).filter({ hasText: 'Continue' }));
      await until('the dispatch', () => api.dispatches.length === 1);
      assert.equal(api.dispatches[0].task, 'Continue');
      await page.waitForTimeout(300);
      // Below the three-pane width the same box moves on into the new chat
      // (replaceMobileComposerContent), so the draft is there, on screen.
      const kept = three ? task : 'agent-followup-qr_dispatched';
      assert.equal(await page.evaluate(id => textareaValues[id], kept), 'my own idea');
      if (!three) assert.equal(await page.locator(`#${kept}`).inputValue(), 'my own idea');
    });

    await check(`${name} no page errors`, async () => assert.equal(api.errors.join(' ;; '), ''));
    await ctx.close();
  }

  // ── Editors ──
  for (const layout of [LAYOUTS[0], LAYOUTS[3]]) {
    const { name, touch } = layout;
    const { ctx, page, api } = await open(layout);
    const target = `agent-followup-${SID}`;
    const tap = loc => (touch ? loc.tap() : loc.click());
    const passcode = async () => {
      const input = page.locator('input[id^="hp-passcode-"]');
      await input.waitFor();
      await input.fill('smoke-passcode');
      await input.press('Enter');
    };
    await openChat(page);
    await rowOf(page, target).waitFor();

    await check(`${name} project dialog adds a reply and hides a global one`, async () => {
      // A phone chat header has no project menu; "+" is the way in from here.
      if (touch) {
        await rowOf(page, target).locator('.qr-more').tap();
        await page.locator('.qr-menu .qr-edit').tap();
      } else {
        await modalOf(page).locator('.modal-menu-btn').first().click();
        await modalOf(page).locator('.modal-menu-item', { hasText: 'Quick replies' }).click();
      }
      const dialog = page.locator('#quick-replies-overlay');
      await dialog.waitFor();
      await dialog.locator('#qr-project-list').fill('Run the smokes\n\nCommit it');
      // Settings inputs are right-aligned; a list of replies must start where the text starts.
      assert.equal(await dialog.locator('#qr-project-list').evaluate(el => getComputedStyle(el).textAlign), 'start');
      await dialog.locator('.qr-global', { hasText: 'Continue' }).locator('input').uncheck();
      await page.screenshot({ path: resolve(shots, `${name}-project-dialog.png`) });
      await dialog.locator('.btn-add').click();
      await until('the dialog to close', async () => (await dialog.count()) === 0);
      assert.deepEqual(api.projectPuts.at(-1), { project: ['Run the smokes', 'Commit it'], hidden: ['Continue'] });
      await until('the row', async () => (await chipsOf(page, target).count()) === 5);
      assert.deepEqual(await chipsOf(page, target).allTextContents(),
        ['Explain what you did - briefly', 'Simplify it for me', "What's blocking you?", 'Run the smokes', 'Commit it']);
    });

    await check(`${name} save a sent message: this project`, async () => {
      const bubble = modalOf(page).locator(`#agent-output-${SID} .agent-line-prompt`).filter({ hasText: 'Run the whole suite again' });
      await bubble.scrollIntoViewIfNeeded();
      if (!touch) await bubble.hover();
      await tap(bubble.locator('.msg-qr-btn'));
      const chooser = page.locator('.qr-save');
      await chooser.waitFor();
      await page.screenshot({ path: resolve(shots, `${name}-save-chooser.png`) });
      await tap(chooser.locator('button', { hasText: 'This project' }));
      await until('the project save', () => api.project.includes('Run the whole suite again'));
      assert.equal(api.configPuts.length, 0);
    });

    await check(`${name} save a sent message: everywhere`, async () => {
      api.project = [];
      const bubble = modalOf(page).locator(`#agent-output-${SID} .agent-line-prompt`).filter({ hasText: 'Run the whole suite again' });
      await bubble.scrollIntoViewIfNeeded();
      if (!touch) await bubble.hover();
      await tap(bubble.locator('.msg-qr-btn'));
      await tap(page.locator('.qr-save button', { hasText: 'Everywhere' }));
      await passcode();
      await until('the config save', () => api.configPuts.length === 1);
      assert.deepEqual(api.configPuts[0].quick_replies, [...DEFAULTS, 'Run the whole suite again']);
      await until('the new chip', async () => (await chipsOf(page, target).filter({ hasText: 'Run the whole suite again' }).count()) === 1);
    });

    await check(`${name} Settings > Floor defaults edits the global set`, async () => {
      await page.evaluate(() => window.openSettings());
      // Settings has no Agent page any more: its fields live in "Floor defaults",
      // which the Settings search points to.
      await page.locator('#settings-search').fill('quick replies');
      await page.locator('#settings-moved-results .settings-list-row', { hasText: 'Floor defaults' }).click();
      const field = page.locator('#floor-pref-quick_replies');
      await field.waitFor();
      assert.equal(await field.inputValue(), api.global.join('\n'));
      await field.fill('Ship it\nContinue');
      assert.equal(await field.evaluate(el => getComputedStyle(el).textAlign), 'start');
      await field.scrollIntoViewIfNeeded();
      await page.screenshot({ path: resolve(shots, `${name}-settings.png`) });
      await page.locator('.floor-preferences-footer .btn-add').click();
      await passcode();
      await until('the settings save', () => api.configPuts.length === 2);
      assert.deepEqual(api.configPuts[1].quick_replies, ['Ship it', 'Continue']);
      // Continue stays hidden in this project.
      await until('the row', async () => (await chipsOf(page, target).allTextContents()).join() === 'Ship it');
    });

    await check(`${name} editors: no page errors`, async () => assert.equal(api.errors.join(' ;; '), ''));
    await ctx.close();
  }
} finally {
  await browser.close();
}

console.log(`\nquick-replies: ${passed} passed, ${failures.length} failed`);
if (failures.length) process.exitCode = 1;
