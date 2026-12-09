#!/usr/bin/env node
// MC-1235: the real SPA uses the same Desk pick on Home, Brief and the piece page.
// Live-mode requests are intercepted so only fixture data is written.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const shots = resolve(root, '_scratch/mc-1235');
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const claydo = readFileSync(resolve(root, 'assets/claydo-idle.webp'));
const staticFiles = loadStaticJsCss(root);
const presencePath = '/api/desk/presence/clayrune';
const characters = [
  { scope: 'global', name: 'claydo', agent_name: 'Claydo', avatar: '🧱' },
  { scope: 'global', name: 'dave', agent_name: 'Dave', avatar: '🛡️' },
  { scope: 'global', name: 'marlow', agent_name: 'Marlow', avatar: '🦉' },
];

async function run(browser, width, height) {
  const workspace = workspaceFromFixtures();
  const project = workspace.projects.find((row) => row.id === 'clayrune');
  const campaign = workspace.campaigns.find((row) => row.id === 'camp-1');
  project.presence.desk_agent = 'global:claydo';
  campaign.how.agent = 'global:marlow';
  const writes = [];
  const errors = [];
  const context = await browser.newContext({ viewport: { width, height } });
  try {
    const page = await context.newPage();
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/*', async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const json = (body) => route.fulfill({ json: body });
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
      if (path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp', body: claydo });
      const file = staticFiles[path];
      if (file) return route.fulfill({ contentType: file[0], body: file[1] });
      if (path === '/api/config') return json({ desk_v1_live: true });
      if (path === '/api/projects') return json([{ ...project, status: 'active', activity_log: [], backlog: [] }]);
      if (path === '/api/characters') return json(characters);
      if (path === '/api/desk/workspace') return json(workspace);
      if (path === '/api/engine/preferences') return json({ providers: [{
        name: 'claude', display_name: 'Claude', model_selection: true,
        models: [{ id: 'claude-sonnet-5-5', label: 'Sonnet 5.5' }],
        efforts: ['low', 'medium', 'high'],
      }] });
      if (path === '/api/engine/preview') return json({ provider: 'claude', model: 'claude-sonnet-5-5' });
      if (path === '/api/desk/research-capabilities') return json({ label: 'Can search the web (read-only)' });
      if (path.endsWith('/chat') && request.method() === 'GET') return json({ thread: [] });
      if (request.method() === 'PATCH') {
        const body = request.postDataJSON();
        writes.push({ path, body });
        if (path === presencePath) {
          Object.assign(project.presence, body);
          return json(project.presence);
        }
      }
      return route.abort();
    });
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    await page.locator('.desk-v1-calendar-home').waitFor();
    await page.evaluate(() => window.deskV1Nav('campaigns'));

    const nav = (route, params) => page.evaluate(([key, values]) => window.deskV1Nav(key, values), [route, params]);
    const name = (selector, expected) => page.waitForFunction(
      ([sel, txt]) => document.querySelector(sel)?.textContent.trim() === txt, [selector, expected],
    );
    const home = (expected) => page.locator('.desk-v1-home-block-agent[data-project-id="clayrune"]')
      .filter({ hasText: `${expected} plans & writes` }).waitFor();
    const openBrief = async () => {
      await nav('campaign', { campaignId: 'camp-1' });
      await page.locator('[data-stop="how"]').click();
    };
    const openPiece = () => nav('piece', { campaignId: 'camp-1', familyId: 'fam-30-testers' });
    // The campaign talks through the Desk conversation, so the bar names its agent.
    const campaignName = '.desk-v1-agent-bar [data-bar-name]';
    // The post page has no agent box of its own either; the bar names the agent there too.
    const pieceName = async (expected) => {
      await page.locator('#desk-v1-piece-body').waitFor();
      assert.equal(await page.locator('#desk-v1-piece-rightcol').count(), 0);
      await name(campaignName, expected);
    };
    const presenceResponse = () => page.waitForResponse((res) => new URL(res.url()).pathname === presencePath &&
      res.request().method() === 'PATCH');

    await home('Claydo');
    await openBrief();
    await name(campaignName, 'Claydo');
    await openPiece();
    await pieceName('Claydo');
    await openBrief();
    const picker = page.locator('[data-how-agent]');
    await name('[data-how-agent] .desk-v1-agentpick-name', 'Claydo');
    assert.match(await page.locator('[data-how-agent-hint]').textContent(), /whole Desk.*every campaign/);
    await picker.click();
    const response = presenceResponse();
    await page.locator('.desk-v1-agentlist [data-agent-id="global:dave"]').click();
    assert.ok((await response).ok());
    await name('[data-how-agent] .desk-v1-agentpick-name', 'Dave');
    await name(campaignName, 'Dave');
    await page.locator('[data-how-model] option', { hasText: 'Sonnet 5.5' }).first().waitFor({ state: 'attached' });
    await picker.scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(shots, `brief-picker-${width}.png`), animations: 'disabled' });
    await openPiece();
    await pieceName('Dave');
    await nav('campaigns', {});
    await home('Dave');
    assert.deepEqual(writes, [{ path: presencePath, body: { desk_agent: 'global:dave' } }]);
    assert.equal(await page.evaluate(() => window.DeskV1Store.state().campaigns.find((row) => row.id === 'camp-1').how.agent),
                 'global:marlow');
    const undo = presenceResponse();
    await page.locator('#desk-v1-undo').click();
    assert.ok((await undo).ok());
    await home('Claydo');
    assert.deepEqual(writes[1], { path: presencePath, body: { desk_agent: 'global:claydo' } });
    assert.equal(writes.length, 2);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: Home, campaign and piece follow Claydo → Dave. Change and Undo each PATCH presence once. Marlow remains stored.`);
  } finally {
    await context.close();
  }
}

mkdirSync(shots, { recursive: true });
const browser = await chromium.launch();
try {
  await run(browser, 1440, 950);
  await run(browser, 390, 844);
} finally {
  await browser.close();
}
