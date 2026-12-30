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
const noon = new Date();
noon.setHours(12, 0, 0, 0);
const now = noon.getTime() / 1000;
const yesterday = new Date(noon);
yesterday.setDate(yesterday.getDate() - 1);
const earlier = new Date(noon);
earlier.setDate(earlier.getDate() - 2);
const sentText = 'Please proceed with the checklist.';
const richReply = [
  'The **release checklist** is ready for approval.',
  '',
  '| Platform | Check |', '| --- | --- |', '| Windows | Pass |',
  '',
  '```powershell', 'Write-Output "ok"', '```',
  '/smoke/preview.png', '[file:/smoke/checklist.txt|Download checklist]',
  '```mermaid', 'flowchart LR', 'A --> B', '```',
  '```mc:question', JSON.stringify({ questions: [{ question: 'When should the release go out?',
    options: [{ label: 'After QA' }, { label: 'Tomorrow' }] }] }), '```',
  '```mc:question', '{"private-fixture-key":',
].join('\n');
const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jA14AAAAASUVORK5CYII=', 'base64');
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
    let working = false;
    let arrived = 0;
    let acceptedCount = 0;
    let uploads = false;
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
      if (path === '/api/agent/upload-image') {
        return uploads ? json({ ok: true, path: '/smoke/uploads/shot.png' }) : json({ error: 'disk full' }, 500);
      }
      if (path === '/api/serve-image') return route.fulfill({ contentType: 'image/png', body: image });
      if (path === '/api/projects') return json([project]);
      if (path.endsWith('/quick-replies')) return json({ global: ['Continue', 'Commit and push'], project: [], hidden: [] });
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path.endsWith('/conversations')) return json(chats);
      if (path.endsWith('/agent/status')) return json({ sessions: [] });
      if (path.endsWith('/agent/log') || path === '/api/characters') return json([]);
      if (path.endsWith('/session/first/reconstruct')) return json({ session_id: 'first',
        claude_session_id: 'native-first', log_lines: ['Classic fixture working notes'], task: 'Release review' });
      if (path.endsWith('/agent-timeline')) {
        timelineGets++;
        const first = topic('first', 'Release review', 60, true);
        const second = { ...topic('second', 'Build notes', newer ? 120 : 30, newer && !working), working };
        const topics = newer ? [second, first] : [first, second];
        const all = [
          item(first, 'a', 60, 'agent', richReply),
          item(second, 'b', yesterday.getTime() / 1000 - now, 'unknown', 'Can you check the Windows installer as well?'),
          item(first, 'c', earlier.getTime() / 1000 - now, 'human', 'Please pull together the release checklist.'),
        ];
        if (newer) all.unshift(item(second, 'd', 120, 'agent', 'The Windows installer passed its startup check.'));
        for (let index = 1; index <= arrived; index++) {
          all.unshift({ ...item(first, 'sent-' + index, 120 + index, 'human', sentText), timeline_send_at: now + index });
        }
        const items = all.filter(i => !url.searchParams.has('topic') || i.topic_id === url.searchParams.get('topic'));
        return json({ items, topics, next_cursor: null });
      }
      if (path.endsWith('/agent/send')) {
        requests.push(route.request().postDataJSON());
        if (!accepted) return json({ error: 'The topic is unavailable.' }, 409);
        acceptedCount++;
        return json({ ok: true, session_id: 'first', queued: acceptedCount === 1, timeline_send_at: now + acceptedCount });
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
    const unknown = panel.locator('article[title="Sender unconfirmed"]');
    assert.match(await unknown.getAttribute('class'), /is-human is-unknown/);
    assert.equal(await panel.getByText('Sender unconfirmed', { exact: true }).count(), 0);
    const days = await panel.locator('.timeline-day').allTextContents();
    assert.match(days[0], /^\w{3}, \w{3} \d{1,2}(, \d{4})?$/);
    assert.deepEqual(days.slice(1), ['Yesterday', 'Today']);
    assert.equal(await panel.locator('.hl-bold').first().textContent(), 'release checklist');
    assert.equal(await panel.locator('table td').first().textContent(), 'Windows');
    assert.equal(await panel.locator('.code-block .hl-codeblock').textContent(), 'Write-Output "ok"');
    assert.ok(await panel.getByRole('button', { name: 'Copy code' }).count());
    await panel.locator('img.agent-img-ok').waitFor();
    assert.match(await panel.getByRole('link', { name: 'Download checklist' }).getAttribute('href'), /api\/serve-file/);
    assert.equal(await panel.locator('.mermaid-block').getAttribute('data-source'), 'flowchart LR\nA --> B');
    await panel.getByText('When should the release go out?').waitFor();
    await panel.getByText('After QA', { exact: true }).waitFor();
    await panel.getByText('Tomorrow', { exact: true }).waitFor();
    await panel.getByText('Question details unavailable.').waitFor();
    assert.doesNotMatch(await panel.innerText(), /mc:question|private-fixture-key|"questions"/);
    assert.match(await panel.locator('strong[data-target]').innerText(), /Release review/);
    const place = () => panel.locator('.timeline-scroll').evaluate(el => ({
      top: el.scrollTop, room: el.scrollHeight - el.clientHeight, left: el.scrollHeight - el.clientHeight - el.scrollTop }));
    const settle = () => page.waitForTimeout(300);
    await settle();
    const opened = await place();
    assert.ok(opened.room > 200 && opened.left < 48, `opens at the newest message: ${JSON.stringify(opened)}`);
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    await settle();
    assert.ok((await place()).left < 48, 'a modal refresh stays at the newest message');
    await panel.locator('.timeline-scroll').evaluate(el => { el.scrollTop = 60; });
    await settle();
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    await settle();
    assert.ok(Math.abs((await place()).top - 60) < 3, 'a modal refresh keeps the reading position');
    assert.equal(await panel.evaluate(el => el.scrollWidth - el.clientWidth), 0, 'nothing is wider than the view');
    const draft = panel.getByRole('textbox', { name: 'Message' });
    const boxHeight = () => draft.evaluate(el => el.offsetHeight);
    const oneRow = await boxHeight();
    assert.ok(oneRow >= 40 && oneRow <= 46, `the empty box is one row: ${oneRow}px`);
    await draft.fill('one\ntwo\nthree');
    const threeRows = await boxHeight();
    assert.ok(threeRows > oneRow + 30, `the box grows with the text: ${threeRows}px`);
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.equal(await draft.inputValue(), 'one\ntwo\nthree', 'a modal refresh keeps the draft');
    await draft.fill('one');
    assert.equal(await boxHeight(), oneRow, 'a modal refresh does not freeze the box height');
    await draft.fill(sentText);
    newer = true;
    await panel.getByText('The Windows installer passed its startup check.').waitFor({ timeout: 8_000 });
    assert.equal(await panel.locator('strong[data-target]').innerText(), 'Release review');
    await panel.getByRole('button', { name: 'Send message' }).click();
    await panel.getByText('The topic is unavailable.').waitFor();
    assert.equal(await draft.inputValue(), sentText);
    assert.deepEqual(requests[0], { message: sentText, session_id: 'first',
      require_existing: true, send_mode: 'queue' });
    accepted = true;
    await panel.getByRole('button', { name: 'Send message' }).click();
    await panel.getByText('Waiting for its turn', { exact: true }).waitFor();
    assert.equal(await panel.locator('article').last().locator('.timeline-message-text').textContent(), sentText);
    assert.equal(await draft.inputValue(), '');
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    await panel.getByText('Waiting for its turn', { exact: true }).waitFor();
    assert.equal(await draft.inputValue(), '', 'a modal refresh does not bring sent words back');
    await draft.fill(sentText);
    await panel.getByRole('button', { name: 'Send message' }).click();
    await panel.getByText('Sent', { exact: true }).waitFor();
    assert.equal(await panel.getByText(sentText, { exact: true }).count(), 2);
    arrived = 1;
    await panel.getByText('Waiting for its turn', { exact: true }).waitFor({ state: 'detached' });
    assert.equal(await panel.getByText(sentText, { exact: true }).count(), 2);
    await panel.getByText('Sent', { exact: true }).waitFor();
    arrived = 2;
    await panel.getByText('Sent', { exact: true }).waitFor({ state: 'detached' });
    assert.equal(await panel.getByText(sentText, { exact: true }).count(), 2);
    await panel.getByRole('button', { name: 'Back to chats' }).click();
    await panel.waitFor({ state: 'detached' });
    if (phone) await page.locator('.conv-row').first().waitFor();
    await page.evaluate(({ pid, phone }) => {
      if (phone) window.openConversation(pid, 'native-first', 'first', false);
      else window.openChannelPerson(pid, 'global:elm');
    }, { pid: project.id, phone });
    await panel.locator('article').first().waitFor();
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.equal(await draft.inputValue(), '', 'leaving and coming back does not bring sent words back');
    assert.equal(await panel.locator('strong[data-target]').innerText(), 'Build notes');
    await draft.fill('Half a thought');
    const sends = requests.length;
    await panel.getByRole('button', { name: 'Continue', exact: true }).click();
    await panel.locator('.timeline-message-text').getByText('Continue', { exact: true }).waitFor();
    assert.equal(requests.length, sends + 1);
    assert.deepEqual([requests.at(-1).message, requests.at(-1).session_id], ['Continue', 'second'], 'a quick reply goes to the topic shown');
    assert.equal(await draft.inputValue(), 'Half a thought', 'a quick reply leaves the draft alone');
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.equal(await draft.inputValue(), 'Half a thought');
    await panel.getByRole('button', { name: 'Continue', exact: true }).waitFor();
    // Emoji, attach, camera and dictation, as in a normal chat.
    const label = name => panel.getByRole('button', { name, exact: true });
    await label('Insert emoji').click();
    await page.locator('.chat-emoji-pop .cep-cell').first().click();
    assert.match(await draft.inputValue(), /^Half a thought\S+$/, 'an emoji lands in the box');
    await page.keyboard.press('Escape');
    await draft.fill('');
    await panel.getByTitle(/^Voice dictation/).waitFor();
    assert.equal(await label('Take a photo').count(), phone ? 1 : 0);
    const shot = { name: 'shot.png', mimeType: 'image/png', buffer: image };
    const chooser = page.waitForEvent('filechooser');
    await label('Attach files').click();
    await (await chooser).setFiles(shot);
    await panel.locator('.agent-image-preview img').waitFor();
    await panel.locator('.create-preview-remove').click();
    await panel.locator('.agent-image-preview').waitFor({ state: 'detached' });
    await panel.locator('input[type=file]').first().setInputFiles(shot);
    await panel.locator('.agent-image-preview img').waitFor();
    if (process.argv[2]) await page.screenshot({ path: process.argv[2].replace(/\.png$/, `-box-${width}.png`), scale: 'css' });
    await draft.pressSequentially('Look at this');
    const before = requests.length;
    await label('Send message').click();
    await panel.locator('[data-error]').getByText('The server did not take "shot.png": disk full.').waitFor();
    assert.equal(requests.length, before, 'nothing is sent without its file');
    assert.equal(await draft.inputValue(), 'Look at this');
    await panel.locator('.agent-image-preview').waitFor();
    uploads = true;
    await label('Send message').click();
    await panel.locator('.agent-image-preview').waitFor({ state: 'detached' });
    assert.equal(requests.at(-1).message, 'Look at this\n\n[Screenshot: /smoke/uploads/shot.png]');
    assert.equal(await draft.inputValue(), '');
    // One label per run of messages in the same topic.
    const labels = await panel.locator('article').evaluateAll(rows => rows.map(row => [
      row.dataset.topic, !!row.querySelector('.timeline-message-meta [data-open]')]));
    assert.ok(labels.some(([, named]) => !named), "some messages share a label");
    labels.forEach(([topic, named], index) => assert.equal(named, topic !== labels[index - 1]?.[0], `label ${index}`));
    assert.equal(await panel.locator('.timeline-working').count(), 0);
    working = true;
    const dots = panel.locator('.timeline-working');
    await dots.waitFor({ timeout: 8_000 });
    assert.equal(await dots.getAttribute('aria-label'), 'Elm is working in Build notes');
    assert.equal(await dots.locator('.act-dot').count(), 3);
    const inset = await panel.evaluate(el => el.querySelector('.timeline-working .typing-indicator').getBoundingClientRect().left
      - el.querySelector('.timeline-scroll').getBoundingClientRect().left);
    assert.ok(inset >= 8, `the working dots are not cut off: ${inset}px`);
    assert.ok((await place()).left < 48, 'the working dots are in view at the newest message');
    const topics = panel.locator('.timeline-topics');
    const bounds = await topics.boundingBox();
    const scroll = await panel.locator('.timeline-scroll').boundingBox();
    assert.ok(scroll && scroll.height > 100 && scroll.width <= width);
    if (phone) assert.equal(bounds, null, 'no row of topic tabs on a phone');
    else assert.ok(bounds.x < scroll.x);
    if (phone && process.argv[2]) await page.screenshot({ path: process.argv[2], scale: 'css' });
    if (phone) await page.setViewportSize({ width: 1280, height: 915 });   // a foldable, opened
    await topics.getByRole('button', { name: 'Build notes', exact: true }).click();
    if (phone) await page.setViewportSize({ width, height: 915 });
    await panel.getByText('The Windows installer passed its startup check.').waitFor();
    assert.equal(await panel.getByText('The release checklist is ready for approval.').count(), 0);
    await topics.getByRole('button', { name: 'All', exact: true }).click();
    if (phone) await topics.waitFor({ state: 'hidden' });
    if (phone) {
      const chatRow = page.locator('.conv-row').first();
      await page.evaluate(() => history.back());
      await panel.waitFor({ state: 'detached' });
      await chatRow.waitFor();
      assert.equal(await page.evaluate(pid => openModals.has(pid), project.id), true, 'Back from the timeline shows the chat list');
      await page.evaluate(() => history.back());
      await page.waitForFunction(pid => !openModals.has(pid), project.id);
      await page.evaluate(pid => window.openProjectModal(pid), project.id);
      await chatRow.waitFor();
      await chatRow.click();
      await panel.locator('article').first().waitFor();
    }
    await panel.locator('.timeline-question').filter({ hasText: 'When should the release go out?' })
      .getByRole('button', { name: 'Answer in chat' }).click();
    await page.getByText('Classic fixture working notes').first().waitFor();
    assert.equal(await panel.count(), 0);
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: Classic opt-in, rich replies, questions, dates, muted prompts, topic routing, draft retention, queued and sent echoes, modal refresh, no duplicate, one-row box, cleared after send, quick replies, emoji, files, dictation, working dots, phone Back`);
    await page.close();
  }
} finally {
  await browser.close();
}
