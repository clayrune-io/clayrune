import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'http://rail-project-lead.smoke';
const staticFiles = loadStaticJsCss(fileURLToPath(new URL('../..', import.meta.url)), { lazyDesk: true });
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const [base] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const character = (name, agent_name, scope = 'global') => ({ name, agent_name, scope });
const lead = character('guide', 'Guide');
const other = character('reviewer', 'Reviewer');
const sameName = character('guide', 'Project Guide', 'project');
const row = (id, persona, mtime) => ({
  claude_session_id: id, mc_session_id: `mc-${id}`, character: persona, mtime,
  first_user: `Discuss ${id}`, last_user: `Discuss ${id}`, status: 'completed', turns: 2,
});
const waiting = { ...row('waiting', other, 500), waiting_for_question: true };
const rows = [waiting, row('namesake', sameName, 400), row('lead-hidden', lead, 300),
  row('lead-newest', lead, 200), row('lead-older', lead, 100)];
const projects = [
  { ...base, id: 'with_lead', default_character: 'global:guide' },
  { ...base, id: 'no_history', default_character: 'global:guide' },
  { ...base, id: 'no_default' },
].map(project => ({ ...project, project_path: `/smoke/${project.id}` }));
const fixtureRows = { with_lead: rows, no_history: [waiting], no_default: rows };
const normalOrder = ['waiting', 'namesake', 'lead-newest', 'lead-older'];
const modes = [
  { viewport: { width: 1280, height: 800 } },
  { viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true },
];

const browser = await chromium.launch();
const failures = [];
try {
  for (const mode of modes) {
    const page = await browser.newPage(mode);
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem('mc_hidden_convos', JSON.stringify({
      with_lead: ['lead-hidden'], no_default: ['lead-hidden'],
    })));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin || route.request().method() !== 'GET') return route.abort();
      const path = url.pathname;
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = staticFiles[path];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = value => route.fulfill({ json: value });
      if (path === '/api/projects') return json(projects);
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path === '/api/characters') return json([lead, other, sameName]);
      const conversations = path.match(/^\/api\/project\/([^/]+)\/conversations$/);
      if (conversations) return json(fixtureRows[conversations[1]] || []);
      if (path.endsWith('/agent/log')) return json([]);
      if (path.endsWith('/agent/status')) return json({ sessions: [] });
      return route.abort();
    });
    await page.route('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs', route =>
      route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
        body: 'export default {initialize() {}};' }));
    await page.goto(origin);
    await page.waitForFunction(() => typeof openProjectModal === 'function' && allProjects.length === 3);

    for (const { id } of projects) {
      await page.evaluate(pid => openProjectModal(pid), id);
      const modal = page.locator(`.modal-window[data-modal-id="${id}"]`);
      await modal.getByRole('tab', { name: 'Chats' }).click();
      const list = modal.locator('.agent-rail-list, .conv-list-scroll');
      const chats = list.locator('.conv-row[data-csid]');
      await chats.first().waitFor();
      const check = (actual, expected, message) => {
        try { assert.deepEqual(actual, expected, message); }
        catch (error) { failures.push(`${mode.viewport.width}px ${id}: ${error.message}`); }
      };
      const chatIds = () => chats.evaluateAll(els => els.map(el => el.dataset.csid));
      check(await chatIds(), id === 'with_lead'
        ? ['lead-newest', 'waiting', 'namesake', 'lead-older']
        : (id === 'no_history' ? ['waiting'] : normalOrder), 'Chats order');
      if (id === 'with_lead') {
        await list.getByRole('button', { name: 'Show 1 hidden' }).click();
        check(await chatIds(), ['lead-hidden', ...normalOrder], 'revealed newest lead chat takes the first row');
        await list.getByRole('button', { name: 'Hide 1 hidden' }).click();
        await page.evaluate(({ pid, persona }) => {
          agentStatusCache['mc-namesake'] = { projectId: pid, character: persona, status: 'running' };
        }, { pid: id, persona: sameName });
      }

      await modal.getByRole('tab', { name: 'Channel' }).click();
      const people = list.locator('.channel-row');
      await people.first().waitFor();
      const order = await list.locator('.channel-row, .channel-section-header').evaluateAll(els =>
        els.map(el => el.dataset.charKey || el.textContent.trim()));
      check(order, id === 'with_lead' ? ['global:guide', 'In the room1', 'project:guide', 'Bench1', 'global:reviewer']
        : (id === 'no_history' ? ['global:guide', 'Bench1', 'global:reviewer']
          : ['Bench3', 'global:reviewer', 'project:guide', 'global:guide']), 'Channel order and group counts');
      if (id === 'no_history') {
        const leadRow = list.locator('.channel-row[data-char-key="global:guide"]');
        if (await leadRow.count()) {
          await leadRow.getByText('Guide', { exact: true }).waitFor();
          await leadRow.click();
          await list.getByText('No conversations with Guide yet.', { exact: true }).waitFor();
        }
      }
      await page.evaluate(pid => closeModalById(pid), id);
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
} finally {
  await browser.close();
}
assert.deepEqual(failures, []);
console.log('PASS project lead ordering in desktop and phone Chats and Channel');
