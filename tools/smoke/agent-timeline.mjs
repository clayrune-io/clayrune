import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'http://agent-timeline.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(root, { lazyDesk: true });
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project', name: 'Studio', default_character: 'global:elm' };
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const chats = [{ claude_session_id: 'native-first', mc_session_id: 'first', label: 'Release review',
  first_user: 'Release review', character, turns: 2 }];
const now = 1798495200;
const topic = (id, title, delta, waiting = false) => ({
  id, session: id, title, native_id: 'native-' + id, provider: 'claude',
  live: false, waiting, working: false, time: now + delta,
});
const item = (t, id, delta, who, text) => ({
  id, session: t.id, topic_id: t.id, topic_title: t.title, who, text, time: now + delta, needs_reply: t.waiting,
});
const browser = await chromium.launch();
try {
  for (const width of [412, 1280]) {
    const phone = width === 412;
    const page = await browser.newPage({ ...(phone ? devices['Pixel 7'] : {}), viewport: { width, height: 915 } });
    const errors = [];
    const requests = [];
    let accepted = false;
    let newer = false;
    let timelineGets = 0;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      if (path === '/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
        return route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
          body: 'export default {initialize() {}};' });
      }
      if (url.origin !== origin) return route.abort();
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = assets[path];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = (value, status = 200) => route.fulfill({ json: value, status });
      if (path === '/api/projects') return json([project]);
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path.endsWith('/conversations')) return json(chats);
      if (path.endsWith('/agent/status')) return json({ sessions: [] });
      if (path.endsWith('/agent/log') || path === '/api/characters') return json([]);
      if (path.endsWith('/session/first/reconstruct')) return json({ session_id: 'first',
        claude_session_id: 'native-first', log_lines: ['Classic fixture working notes'], task: 'Release review' });
      if (path.endsWith('/agent-timeline')) {
        timelineGets++;
        const first = topic('first', 'Release review', 60, true);
        const second = topic('second', 'Build notes', newer ? 120 : 30, newer);
        const topics = newer ? [second, first] : [first, second];
        const all = [
          item(first, 'a', 60, 'agent', 'The release checklist is ready for approval.'),
          item(second, 'b', 30, 'unknown', 'Can you check the Windows installer as well?'),
          item(first, 'c', 10, 'human', 'Please pull together the release checklist.'),
        ];
        if (newer) all.unshift(item(second, 'd', 120, 'agent', 'The Windows installer passed its startup check.'));
        const items = all.filter(i => !url.searchParams.has('topic') || i.topic_id === url.searchParams.get('topic'));
        return json({ items, topics, next_cursor: null });
      }
      if (path.endsWith('/agent/send')) {
        requests.push(route.request().postDataJSON());
        return accepted ? json({ ok: true, session_id: 'first' }) : json({ error: 'The topic is unavailable.' }, 409);
      }
      return route.abort();
    });
    await page.goto(origin);
    await page.waitForFunction(() => typeof window.openProjectModal === 'function' &&
      document.querySelector('[data-id="smoke_alpha"]'));
    await page.evaluate(pid => window.openProjectModal(pid), project.id);
    await page.waitForFunction(pid => conversationsCache[pid]?.length > 0, project.id);
    await page.evaluate(pid => window.openConversation(pid, 'native-first', 'first', false), project.id);
    await page.getByText('Classic fixture working notes').first().waitFor();
    assert.equal(timelineGets, 0);

    await page.evaluate(({ pid, at, phone }) => {
      localStorage.setItem('mc_timeline_seen:' + JSON.stringify([pid, 'global:elm']), String(at));
      window.setConversationView('timeline');
      if (phone) window.openConversation(pid, 'native-first', 'first', false);
      else window.openChannelPerson(pid, 'global:elm');
    }, { pid: project.id, at: now + 45, phone });
    const panel = page.locator('mc-agent-timeline');
    await panel.getByText('The release checklist is ready for approval.').waitFor();
    await panel.getByText('New since you left').waitFor();
    await panel.getByText('Sender unconfirmed').waitFor();
    assert.match(await panel.locator('[data-target]').innerText(), /Release review/);
    const draft = panel.getByRole('textbox', { name: 'Message' });
    await draft.fill('Please proceed with the checklist.');
    newer = true;
    await panel.getByText('The Windows installer passed its startup check.').waitFor({ timeout: 8_000 });
    assert.equal(await panel.locator('[data-target]').innerText(), 'Release review');
    await panel.getByRole('button', { name: 'Send message' }).click();
    await panel.getByText('The topic is unavailable.').waitFor();
    assert.equal(await draft.inputValue(), 'Please proceed with the checklist.');
    assert.deepEqual(requests[0], { message: 'Please proceed with the checklist.', session_id: 'first',
      require_existing: true, send_mode: 'queue' });
    accepted = true;
    await panel.getByRole('button', { name: 'Send message' }).click();
    await page.waitForFunction(() => !document.querySelector('mc-agent-timeline textarea').value);
    const bounds = await panel.locator('.timeline-topics').boundingBox();
    const scroll = await panel.locator('.timeline-scroll').boundingBox();
    assert.ok(bounds && scroll && scroll.height > 100);
    assert.ok(phone ? bounds.y < scroll.y && scroll.width <= width : bounds.x < scroll.x);
    if (phone && process.argv[2]) await page.screenshot({ path: process.argv[2], scale: 'css' });
    await panel.getByRole('button', { name: 'Build notes', exact: true }).first().click();
    await panel.getByText('The Windows installer passed its startup check.').waitFor();
    assert.equal(await panel.getByText('The release checklist is ready for approval.').count(), 0);
    await panel.getByRole('button', { name: 'All', exact: true }).click();
    await panel.locator('[data-open="first"]').first().click();
    await page.getByText('Classic fixture working notes').first().waitFor();
    assert.equal(await panel.count(), 0);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: Classic opt-in, latest messages, topic layout and filter, fixed reply target, refusal retains draft, Classic drill-through`);
    await page.close();
  }
} finally {
  await browser.close();
}
