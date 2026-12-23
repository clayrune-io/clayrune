#!/usr/bin/env node
// MC-1292: exercise the real SPA with fixture projects and fixture chats only.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const assets = loadStaticJsCss(root);
const origin = 'http://project-identity.smoke';
const shots = process.env.MC1292_SCREENSHOTS;
if (shots) mkdirSync(shots, { recursive: true });

const projects = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const [orchard, station] = projects;
const orange = 'var(--project-orange)';
const teal = 'var(--project-teal)';
const plum = 'var(--project-plum)';
Object.assign(orchard, {
  name: 'Orchard Workshop', emoji: '🍊', project_path: '/fixtures/orchard',
  modal_color: { color: orange, bg: 'var(--project-orange-dim)' },
});
Object.assign(station, {
  name: 'Northstar Research Station and Observatory', emoji: '', status: 'active',
  project_path: '/fixtures/northstar', domain: 'general',
  modal_color: { color: teal, bg: 'var(--project-teal-dim)' },
});
projects.push({ ...orchard, id: '_incognito', name: 'Incognito', emoji: '', modal_color: null });

const chats = {
  [orchard.id]: {
    task: 'Workshop opening checklist',
    lines: ['> What should we prepare for the workshop?', 'The sample tiles are ready for the first session.',
      'I would put the tools and instructions on the front table.'],
  },
  [station.id]: {
    task: 'Observatory field notes',
    lines: ['> What should we bring for the evening session?', 'The north deck will be open for observations.',
      'Bring the field notebook and a red flashlight.'],
  },
};
const session = pid => `chat-${pid}`;
const now = new Date().toISOString();
const browser = await chromium.launch();
const check = async (name, fn) => { await fn(); console.log(`PASS ${name}`); };

async function fixture(width, tone) {
  const ctx = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 900 }, hasTouch: width === 390 });
  const rows = structuredClone(projects);
  const errors = [];
  ctx.on('page', page => page.on('pageerror', error => errors.push(error.message)));
  await ctx.addInitScript(({ origin, tone }) => {
    if (location.origin !== origin) return;
    localStorage.setItem('walkthrough_done', '1');
    localStorage.setItem('mc_tone', tone);
  }, { origin, tone });
  await ctx.route('**/*', route => {
    const url = new URL(route.request().url());
    const json = data => route.fulfill({ json: data });
    if (url.hostname === 'cdn.jsdelivr.net' && url.pathname.includes('/mermaid@')) {
      return route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
        body: 'export default { initialize() {}, run: async () => {} };' });
    }
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: index });
    const asset = assets[url.pathname];
    if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
    if (url.pathname === '/api/projects') return json(rows);
    if (url.pathname === '/api/config') return json({});
    if (url.pathname === '/api/local-auth/status') return json({ configured: true });
    if (url.pathname === '/api/characters') return json([]);
    if (url.pathname === '/api/popout/claim') return json({ ok: true });
    const match = url.pathname.match(/^\/api\/project\/([^/]+)(?:\/(.*))?$/);
    if (match) {
      const [, pid, resource] = match;
      const chat = chats[pid];
      if (!resource && route.request().method() === 'POST') {
        Object.assign(rows.find(p => p.id === pid), route.request().postDataJSON());
        return json({ ok: true });
      }
      if (chat && (resource === 'agent/status' || resource?.endsWith('/reconstruct'))) {
        const data = { session_id: session(pid), task: chat.task, status: 'completed', provider: 'claude',
          started_at: now, claude_session_id: `native-${pid}`, log_lines: chat.lines };
        return json(resource === 'agent/status' ? { sessions: [data] } : data);
      }
    }
    return route.abort();
  });
  const page = await ctx.newPage();
  await page.goto(origin);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  return { ctx, page, errors };
}

async function openChat(page, project) {
  await page.evaluate(({ pid, sid, chats }) => {
    for (const [id, chat] of Object.entries(chats)) {
      const sessionId = `chat-${id}`;
      const csid = `native-${id}`;
      conversationsCache[id] = [{ claude_session_id: csid, mc_session_id: sessionId, label: chat.task,
        status: 'completed', turns: 1, mtime: Date.now() / 1000 }];
      agentStatusCache[sessionId] = { projectId: id, status: 'completed', task: chat.task,
        claudeSessionId: csid, provider: 'claude' };
      agentOutputBuffers[sessionId] = chat.lines;
      agentHistory.push({ projectId: id, sessionId, projectName: allProjects.find(p => p.id === id).name,
        task: chat.task, status: 'completed', startedAt: new Date().toISOString() });
    }
    openProjectModal(pid);
    return openConversation(pid, `native-${pid}`, sid, true);
  }, { pid: project.id, sid: session(project.id), chats });
  await page.locator(`#agent-output-${session(project.id)}`).waitFor();
  if (page.viewportSize().width > 960) await page.evaluate(pid => toggleModalMaximize(pid), project.id);
  return page.locator(`.modal-window[data-modal-id="${project.id}"]`);
}

const style = (locator, property) => locator.evaluate((el, prop) => getComputedStyle(el)[prop], property);
const edge = locator => locator.evaluate(el => {
  const swatch = document.createElement('span');
  swatch.style.color = 'var(--project-edge)';
  el.appendChild(swatch);
  const value = getComputedStyle(swatch).color;
  swatch.remove();
  return value;
});
async function shot(page, name) {
  if (shots) await page.screenshot({ path: resolve(shots, `${name}.png`), animations: 'disabled',
    style: '#claydo-fab { visibility: hidden }' });
}

async function accentCheck(header, border, project, color) {
  assert.equal(await project.evaluate(el => el.style.getPropertyValue('--project-accent')), color);
  assert.equal(await style(header, 'borderBottomColor'), await edge(header));
  assert.equal(await style(header, 'borderBottomWidth'), '2px');
  assert.equal(await style(border, 'borderTopColor'), await edge(project));
  assert.equal(await style(border, 'borderTopWidth'), '2px');
}

async function checkPalette(page, phone) {
  const result = await page.evaluate(async phone => {
    const { COLOR_PRESETS, paintProjectAccent } = await import('/static/js/project-chat-identity.js');
    const header = document.querySelector(phone ? '.mch-bar' : '.modal-header[data-project-identity]');
    const title = header.querySelector(phone ? '.mch-title' : '.name-edit');
    const composer = document.querySelector('.agent-chat-input-row');
    const action = composer.querySelector(phone ? '.composer-action .btn-mic' : '.btn-dispatch');
    const before = document.body.className;
    const original = composer.style.getPropertyValue('--project-accent');
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const luma = color => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = color;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b] = [...ctx.getImageData(0, 0, 1, 1).data].map(n => {
        const v = n / 255;
        return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4;
      });
      return .2126 * r + .7152 * g + .0722 * b;
    };
    const contrast = (fg, bg) => {
      const values = [luma(fg), luma(bg)];
      return (Math.max(...values) + .05) / (Math.min(...values) + .05);
    };
    const failures = [];
    const oldColors = ['#fff', '#0f0', '#ff0', '#808080'].map(color => ({ color, label: color }));
    for (const theme of ['dark', 'warm', 'editorial']) {
      document.body.classList.remove('tone-warm', 'tone-editorial');
      if (theme !== 'dark') document.body.classList.add(`tone-${theme}`);
      for (const { color, label } of [...COLOR_PRESETS, ...oldColors]) {
        paintProjectAccent(header, color);
        paintProjectAccent(composer, color);
        const text = contrast(getComputedStyle(title).color, getComputedStyle(header).backgroundColor);
        const button = contrast(getComputedStyle(action).color, getComputedStyle(action).backgroundColor);
        if (text < 4.5 || button < 4.5) failures.push({ theme, label, text, button });
      }
    }
    document.body.className = before;
    paintProjectAccent(header, original);
    paintProjectAccent(composer, original);
    return failures;
  }, phone);
  assert.deepEqual(result, []);
}

try {
  for (const [p, tone, file] of [[orchard, 'warm', 'orchard-desktop'], [station, 'dark', 'northstar-desktop']]) {
    const { ctx, page, errors } = await fixture(1440, tone);
    const modal = await openChat(page, p);
    const header = modal.locator('.modal-header');
    const row = modal.locator('.agent-chat-input-row');
    await check(`1440 ${p.name} header, icon, composer and Send`, async () => {
      await accentCheck(header, row, row, p.modal_color.color);
      assert.equal(await header.locator('.project-chat-icon').textContent(), p.emoji || 'N');
      assert.equal(await style(row.locator('.btn-dispatch'), 'color'), 'rgb(255, 255, 255)');
      assert.equal(await row.locator('textarea').getAttribute('placeholder'), 'Send follow-up...');
      await shot(page, file);
    });
    if (p === orchard) {
      await check('desktop contrast is at least 4.5:1 for 18 colors in 3 themes', () => checkPalette(page, false));
      await check('cross-project split uses owner cue and color in each pane', async () => {
        await modal.locator('.agent-rail-crossproj-btn').click();
        await modal.locator('.agent-rail-crossproj-row').filter({ hasText: station.name }).click();
        for (const owner of [orchard, station]) {
          const pane = modal.locator(`.agent-split-pane[data-sid="${session(owner.id)}"]`);
          assert.equal(await pane.locator('.project-chat-cue').getAttribute('title'), owner.name);
          assert.equal(await style(pane.locator('.agent-chat-input-row'), 'borderTopColor'), await edge(pane));
        }
        await shot(page, 'cross-project-split');
      });
      await check('Appearance repaints an open window and only its own split pane', async () => {
        await modal.locator('.modal-menu-btn').click();
        await modal.getByRole('button', { name: 'Appearance' }).click();
        await modal.locator('button[title="Plum"][onclick^="setProjectColor"]').click();
        const primary = modal.locator('.agent-split-pane.primary');
        const secondary = modal.locator('.agent-split-pane:not(.primary)');
        await page.waitForFunction(color =>
          document.querySelector('.agent-split-pane.primary')?.style.getPropertyValue('--project-accent') === color, plum);
        await accentCheck(header, primary.locator('.agent-chat-input-row'), primary, plum);
        assert.equal(await secondary.evaluate(el => el.style.getPropertyValue('--project-accent')), teal);
      });
      await check('new conversation composer inherits the project color', async () => {
        await modal.locator('.agent-rail-new').click();
        const newRow = modal.locator('.agent-input-row');
        await accentCheck(header, newRow, newRow, plum);
        assert.equal(await style(newRow.locator('.btn-dispatch'), 'color'), 'rgb(255, 255, 255)');
      });
      await check('incognito retains its own fallback look', async () => {
        await page.evaluate(() => openIncognito());
        const inc = page.locator('.modal-window[data-modal-id="_incognito"]');
        await inc.locator('.modal-header').waitFor();
        assert.equal(await inc.locator('.project-chat-icon').textContent(), 'I');
        assert.equal(await style(inc.locator('.modal-header'), 'borderBottomColor'), await edge(inc.locator('.modal-header')));
      });
    }
    assert.deepEqual(errors, []);
    await ctx.close();
  }

  for (const [p, tone, file] of [[orchard, 'warm', 'orchard-phone'], [station, 'editorial', 'northstar-phone']]) {
    const { ctx, page, errors } = await fixture(390, tone);
    const modal = await openChat(page, p);
    const bar = modal.locator('.mch-bar');
    const row = modal.locator('.agent-chat-input-row');
    const field = row.locator('.composer-field');
    const sid = session(p.id);
    await check(`390 ${p.name} collapsed header, composer and mic`, async () => {
      await accentCheck(bar, field, row, p.modal_color.color);
      assert.equal(await bar.locator('.project-chat-icon').textContent(), p.emoji || 'N');
      assert.equal(await bar.locator('.mch-title').getAttribute('title'), p.name);
      const titleBox = await bar.locator('.mch-title').boundingBox();
      const closeBox = await bar.locator('.mch-close').boundingBox();
      assert.ok(titleBox.width > 85 && closeBox.x + closeBox.width <= 390);
      assert.equal(await style(row.locator('.composer-action .btn-mic'), 'color'), 'rgb(255, 255, 255)');
      await shot(page, file);
    });
    if (p === orchard) {
      await check('phone contrast is at least 4.5:1 for 18 colors in 3 themes', () => checkPalette(page, true));
    }
    await check(`390 ${p.name} expanded header and round Send`, async () => {
      await bar.locator('.mch-expand').click();
      await accentCheck(modal.locator('.modal-header'), field, row, p.modal_color.color);
      const text = row.locator('textarea');
      await text.fill('A fixture reply');
      await row.locator('.btn-send-arrow').waitFor();
      assert.equal(await style(row.locator('.btn-send-arrow'), 'color'), 'rgb(255, 255, 255)');
    });
    if (p === orchard) {
      await check('running composer preserves Stop, Interrupt, recording and drag-over signals', async () => {
        await page.evaluate(({ pid, sid }) => {
          agentStatusCache[sid].status = 'running';
          refreshModalById(pid);
        }, { pid: p.id, sid });
        await accentCheck(modal.locator('.modal-header'), field, row, orange);
        const stop = modal.locator('.agent-chat-statusrow .btn-stop');
        const interrupt = row.locator('.btn-interrupt-send');
        const before = await Promise.all([style(stop, 'backgroundColor'), style(interrupt, 'backgroundColor')]);
        await row.evaluate(el => el.style.setProperty('--project-accent', 'var(--project-plum)'));
        assert.deepEqual(await Promise.all([style(stop, 'backgroundColor'), style(interrupt, 'backgroundColor')]), before);
        await row.evaluate(el => el.style.setProperty('--project-accent', 'var(--project-orange)'));
        const mic = row.locator('.composer-action .btn-mic');
        await mic.evaluate(el => el.classList.add('recording'));
        assert.equal(await style(mic, 'backgroundColor'), 'rgb(232, 90, 74)');
        await row.evaluate(el => el.classList.add('drag-over'));
        assert.notEqual(await style(field, 'borderTopColor'), await edge(row));
      });
      await check('390 new conversation composer keeps its color when typing switches mic to Start', async () => {
        await page.evaluate(pid => newAgentTab(pid), p.id);
        const newRow = modal.locator('.agent-input-row');
        await accentCheck(modal.locator('.modal-header'), newRow.locator('.composer-field'), newRow, orange);
        const mic = await style(newRow.locator('.composer-action .btn-mic'), 'backgroundColor');
        await newRow.locator('textarea').fill('Prepare a fixture checklist');
        const start = newRow.locator('.composer-action .btn-send-arrow');
        await start.waitFor();
        assert.equal(await style(start, 'backgroundColor'), mic);
      });
    }
    assert.deepEqual(errors, []);
    await ctx.close();
  }

  const { ctx, page, errors } = await fixture(1440, 'warm');
  await check('popped-out chat retains a visible project cue and matching composer', async () => {
    await page.goto(`${origin}/?popout=1&p=${orchard.id}&s=${session(orchard.id)}`);
    const cue = page.locator('.project-popout-cue');
    const row = page.locator('.agent-chat-input-row');
    await cue.waitFor();
    assert.equal(await cue.locator('.project-chat-cue').getAttribute('title'), orchard.name);
    await accentCheck(cue, row, row, orange);
  });
  await check('confirmed menu change also repaints an already open pop-out', async () => {
    const dashboard = await ctx.newPage();
    await dashboard.goto(origin);
    await dashboard.waitForSelector('#projects-col .card');
    const modal = await openChat(dashboard, orchard);
    await modal.locator('.modal-menu-btn').click();
    await modal.getByRole('button', { name: 'Appearance' }).click();
    await modal.locator('button[title="Plum"][onclick^="setProjectColor"]').click();
    await page.waitForFunction(color =>
      document.querySelector('.project-popout-cue')?.style.getPropertyValue('--project-accent') === color, plum);
    const row = page.locator('.agent-chat-input-row');
    await accentCheck(page.locator('.project-popout-cue'), row, row, plum);
  });
  assert.deepEqual(errors, []);
  await ctx.close();
} finally {
  await browser.close();
}
