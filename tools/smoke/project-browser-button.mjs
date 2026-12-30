// The real project chrome and pane UI, with browser sessions isolated per project.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'https://project-browser-button.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const assets = loadStaticJsCss(root, { lazyDesk: true });
const html = readFileSync(join(root, 'static/index.html'), 'utf8');
const fixtures = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const projects = fixtures.map(project => ({ ...project, project_path: '/smoke/' + project.id,
  name: `${project.name} with a long title for the Release and Distribution Team`, default_character: 'global:elm' }));
const [alpha, beta] = projects.map(project => project.id);
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const chats = [{ claude_session_id: 'native-main', mc_session_id: 'main', first_user: 'Main chat', character, turns: 2 }];
const now = Date.now() / 1000;
const topic = id => ({ id, session: id, title: id === 'main' ? 'Main chat' : 'Release checklist', time: now,
  native_id: `native-${id}`, provider: 'claude', live: false, working: false, waiting: false });
const thread = { ...topic('thread'), id: 'thread:thread', topic_id: 'thread', kind: 'thread', who: 'agent',
  latest_line: 'The checklist is ready.', message_count: 1 };
const shotDir = process.argv[2];

const browser = await chromium.launch();
try {
  for (const width of [412, 1280]) {
    const phone = width === 412;
    const page = await browser.newPage({ ...(phone ? devices['Pixel 7'] : {}), viewport: { width, height: 915 } });
    page.setDefaultTimeout(14000);
    const counts = { [alpha]: 2, [beta]: 3 };
    const errors = [];
    page.on('pageerror', error => {
      if (!error.message.includes('cdn.jsdelivr.net/npm/mermaid')) errors.push(error.message);
    });
    await page.route('**/*', route => {
      const { origin: host, pathname, searchParams } = new URL(route.request().url());
      if (host !== origin) return route.abort();
      if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = assets[pathname];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = value => route.fulfill({ json: value });
      if (pathname === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (pathname === '/api/projects') return json(projects);
      if (pathname.endsWith('/conversations')) return json(chats);
      if (pathname.endsWith('/agent/status')) return json({ sessions: [] });
      if (pathname.endsWith('/agent/log') || pathname === '/api/characters') return json([]);
      if (pathname.includes('/reconstruct')) return json({ session_id: 'main', claude_session_id: 'native-main',
        log_lines: ['Classic release notes'], task: 'Release review' });
      if (pathname.endsWith('/agent-timeline')) {
        return json({ main_id: 'main', next_cursor: null, topics: [topic('main'), topic('thread')], threads: [thread],
          items: searchParams.get('topic') ? [] : [thread] });
      }
      const status = pathname.match(/^\/api\/project\/([^/]+)\/browser\/status$/);
      if (status) {
        const pid = status[1];
        const live = Array.from({ length: counts[pid] || 0 }, (_, index) => ({ session_id: `${pid}-${index}`,
          status: 'running', started_at: `2026-12-30T19:00:0${index}Z`, url: `${origin}/${pid}/${index}` }));
        return json({ sessions: [...live, { session_id: `${pid}-stopped`, status: 'stopped' }] });
      }
      if (pathname === '/api/browser/launch') {
        const { project_id: pid } = route.request().postDataJSON();
        counts[pid] = 1;
        return json({ session_id: `${pid}-0` });
      }
      if (pathname.startsWith('/api/browser/')) return json({ ok: true });
      return route.abort();
    });
    await page.goto(origin);
    await page.waitForFunction(pid => typeof window.openProjectModal === 'function' && document.querySelector(`[data-id="${pid}"]`), alpha);
    await page.evaluate(pid => window.openProjectModal(pid), alpha);
    await page.waitForFunction(pid => conversationsCache[pid]?.length > 0, alpha);
    await page.evaluate(pid => window.openConversation(pid, 'native-main', 'main', false), alpha);

    const modal = pid => page.locator(`#modal-layer > [data-modal-id="${pid}"]`);
    const button = pid => modal(pid).locator('.project-browser-btn:visible');
    const expectCount = (pid, count) => page.waitForFunction(({ pid, count }) => {
      const badges = [...document.querySelectorAll('.project-browser-btn')].filter(el => el.dataset.project === pid)
        .map(el => el.querySelector('.project-browser-count'));
      return badges.length && badges.every(badge => count ? !badge.hidden && badge.textContent === String(count) : badge.hidden);
    }, { pid, count });
    const verify = async (label, pid = alpha) => {
      await expectCount(pid, counts[pid]);
      const geometry = await button(pid).evaluate(el => {
        const header = el.closest('.modal-header, .mch-bar');
        const rect = el.getBoundingClientRect();
        const badge = el.querySelector('.project-browser-count').getBoundingClientRect();
        const overlap = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
          && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
        const other = [...header.querySelectorAll('button, .name-edit')].filter(node => node !== el && node.offsetWidth);
        return { size: getComputedStyle(el).fontSize, weight: getComputedStyle(el).fontWeight,
          left: rect.left, right: rect.right,
          collisions: other.filter(node => overlap(rect, node.getBoundingClientRect()) || overlap(badge, node.getBoundingClientRect()))
            .map(node => node.className) };
      });
      assert.equal(geometry.size, '12.5px');
      assert.equal(geometry.weight, '600');
      assert.ok(geometry.left >= 0 && geometry.right <= width, `${label}: ${JSON.stringify(geometry)}`);
      assert.deepEqual(geometry.collisions, [], `${label}: title and controls clear the Browser button and count`);
      if (shotDir) await page.screenshot({ path: join(shotDir, `browser-${label}-${width}.png`), scale: 'css' });
      const count = counts[pid];
      await button(pid).click();
      const pane = page.locator(`#mc-browser-pane[data-project="${pid}"]`);
      await pane.waitFor();
      await page.waitForFunction(({ pid, index }) => {
        const saved = JSON.parse(localStorage.getItem('mc_browser_pane_open') || 'null');
        return saved?.pid === pid && saved.sid === `${pid}-${index}`;
      }, { pid, index: Math.max(0, count - 1) });
      await page.evaluate(() => window.closeBrowserPane());
      await pane.waitFor({ state: 'detached' });
    };

    await modal(alpha).getByText('Classic release notes', { exact: false }).first().waitFor();
    if (phone) {
      await modal(alpha).locator('.mch-bar').waitFor();
      await verify('classic-collapsed');
      await modal(alpha).getByRole('button', { name: 'Show the full header' }).click();
    }
    await verify('classic');
    assert.equal(await modal(alpha).locator('.agent-chat-statusrow .btn-browser').count(), 0);
    await page.evaluate(({ pid, phone }) => {
      window.setConversationView('timeline');
      if (phone) window.openConversation(pid, 'native-main', 'main', false);
    }, { pid: alpha, phone });
    await modal(alpha).locator('.timeline-main').getByRole('button', { name: /Release checklist/ }).waitFor();
    await verify('main');
    await modal(alpha).locator('.timeline-main').getByRole('button', { name: /Release checklist/ }).click();
    await modal(alpha).locator('.timeline-side').getByRole('textbox').waitFor();
    await verify('thread');
    await modal(alpha).getByTitle('Menu', { exact: true }).click();
    await modal(alpha).getByRole('button', { name: /^Backlog/ }).click();
    await modal(alpha).locator('.modal-tab-content[data-tab="backlog"].active').waitFor();
    await verify('backlog');

    await page.evaluate(pid => window.openProjectModal(pid), beta);
    await button(beta).waitFor();
    await verify('other-project', beta);
    if (!phone) {
      assert.equal(await button(alpha).count(), 1, 'both project windows are open');
      counts[alpha] = 4;
      await expectCount(alpha, 4); // Alpha updates even while Beta has focus.
      await expectCount(beta, 3);
    }
    counts[beta] = 0;
    await expectCount(beta, 0);
    await verify('empty-count', beta);
    await expectCount(beta, 1);
    if (!phone) await expectCount(alpha, 4);
    assert.deepEqual(errors, []);
    await page.close();
    console.log(`PASS ${width}px: Browser placements, long project titles, running counts and pane routing; ${phone ? 'collapsed Classic included' : 'two open projects update independently'}.`);
  }
} finally {
  await browser.close();
}
