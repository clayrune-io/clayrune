// Hybrid conversations through the real dashboard, with isolated API fixtures.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'https://agent-timeline.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const html = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');
const assets = loadStaticJsCss(root, { lazyDesk: true });
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project', name: 'Studio', default_character: 'global:elm' };
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const chats = [{ claude_session_id: 'native-main', mc_session_id: 'main', label: 'Main chat',
  first_user: 'Main chat', character, turns: 2 }];
const now = Math.floor(Date.now() / 1000);
const sentText = 'Please proceed with the checklist.';
const richReply = [
  'The **release checklist** is ready for approval.', '',
  '| Platform | Check |', '| --- | --- |', '| Windows | Pass |', '',
  '```powershell', 'Write-Output "ok"', '```',
  '/smoke/preview.png', '[file:/smoke/checklist.txt|Download checklist]',
  '```mermaid', 'flowchart LR', 'A --> B', '```',
  '```mc:question', JSON.stringify({ questions: [{ question: 'When should the release go out?',
    options: [{ label: 'After QA' }, { label: 'Tomorrow' }] }] }), '```',
].join('\n');
const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jA14AAAAASUVORK5CYII=', 'base64');
const mascot = readFileSync(new URL('../../assets/claydo-idle.webp', import.meta.url));
const topic = (id, title, at, flags = {}) => ({ id, title, session: id, native_id: 'native-' + id,
  provider: 'claude', live: false, working: false, waiting: false, time: at, ...flags });
const item = (sid, id, at, who, text, receipt) => ({ id, topic_id: sid, session: sid, who, text, time: at,
  timeline_send_at: receipt });
const card = (t, count, text) => ({ ...t, id: 'thread:' + t.id, topic_id: t.id, kind: 'thread',
  message_count: count, latest_line: text, who: 'agent' });

async function checkTextControls(page, pane, box) {
  await pane.getByRole('button', { name: 'Insert emoji', exact: true }).click();
  await page.locator('.chat-emoji-pop .cep-cell').first().click();
  assert.match(await box.inputValue(), /\S/);
  await page.keyboard.press('Escape');
  await box.fill('');
  const mic = pane.getByTitle(/^Voice dictation/);
  await mic.click();
  assert.equal(await box.inputValue(), 'Dictated fixture');
  await mic.click();
  await box.fill('');
}

async function pickAttachment(page, pane, name) {
  const chooser = page.waitForEvent('filechooser');
  await pane.getByRole('button', { name: 'Attach files', exact: true }).click();
  await (await chooser).setFiles({ name, mimeType: 'image/png', buffer: image });
}

const browser = await chromium.launch();
try {
  // TIMELINE_WIDTH runs one size, so both can run side by side.
  for (const width of process.env.TIMELINE_WIDTH ? [Number(process.env.TIMELINE_WIDTH)] : [412, 1280]) {
    const phone = width === 412;
    const page = await browser.newPage({ ...(phone ? devices['Pixel 7'] : {}), viewport: { width, height: 915 } });
    await page.addInitScript(() => {
      window.SpeechRecognition = class {
        start() {
          this.onresult({ resultIndex: 0, results: [{ 0: { transcript: 'Dictated fixture' }, isFinal: true }] });
        }
        stop() { this.onend(); }
        abort() {}
      };
    });
    const errors = [], posts = [], sent = [];
    let timelineGets = 0, reject = false, arrivals = 0, showReceipts = false, waiting = false, moved = false;
    let startedThread = false, transcript = false, mainExists = true, uploads = false;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const path = url.pathname;
      if (path === '/npm/mermaid@11/dist/mermaid.esm.min.mjs') {
        return route.fulfill({ contentType: 'text/javascript', headers: { 'Access-Control-Allow-Origin': '*' },
          body: `export default { initialize() {}, async render() { return { svg:
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 190 44" width="190" height="44">'
            + '<rect x="4" y="4" width="58" height="36" rx="8" fill="#f0e4d1" stroke="#bf9e72"/>'
            + '<rect x="127" y="4" width="58" height="36" rx="8" fill="#f0e4d1" stroke="#bf9e72"/>'
            + '<path d="M62 22h65m-8 -4 8 4 -8 4" fill="none" stroke="#8c6c47"/>'
            + '<text x="32" y="27" text-anchor="middle">A</text><text x="156" y="27" text-anchor="middle">B</text></svg>' }; } };` });
      }
      if (url.origin !== origin) return route.abort();
      if (path === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = assets[path];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = (value, status = 200) => route.fulfill({ json: value, status });
      if (path === '/api/agent/upload-image') {
        const name = route.request().postData().includes('main.png') ? 'main.png' : 'thread.png';
        return uploads ? json({ ok: true, path: `/smoke/uploads/${name}` }) : json({ error: 'disk full' }, 500);
      }
      if (path === '/assets/claydo-idle.webp') return route.fulfill({ contentType: 'image/webp', body: mascot });
      if (path === '/api/serve-image') return route.fulfill({ contentType: 'image/png', body: image });
      if (path === '/api/projects') return json([project]);
      if (path.endsWith('/quick-replies')) return json({ global: ['Continue'], project: [], hidden: [] });
      if (path === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (path.endsWith('/conversations')) return json(chats);
      if (path.endsWith('/agent/status')) return json({ sessions: [] });
      if (path.endsWith('/agent/log') || path === '/api/characters') return json([]);
      if (path.includes('/reconstruct')) {
        const sid = path.includes('/release/') ? 'release' : 'main';
        return json({ session_id: sid, claude_session_id: 'native-' + sid,
          log_lines: [`Classic working notes for ${sid}`], task: 'Release review' });
      }
      if (path.endsWith('/agent-timeline')) {
        timelineGets++;
        const main = topic('main', 'Main chat', now - 14, { working: waiting, live: waiting });
        const release = topic('release', 'Release checklist', now - 1, { waiting: true });
        const installer = topic('installer', 'Windows startup', now + (arrivals ? 1 : -40));
        const threadCards = [card(release, 14, 'The checklist is ready for approval.'),
          card(installer, arrivals ? 3 : 2, arrivals ? 'The installer passed startup.' : 'I’ll check the installer.')];
        const topics = [release, installer];
        if (mainExists) topics.push(main);
        if (startedThread) {
          const fresh = topic('fresh', 'Check the build artifacts', now + 5, { working: true, step: 'Reading build.log' });
          topics.push(fresh);
          threadCards.push(card(fresh, 1, 'Check the build artifacts'));
        }
        if (moved) {
          const child = topic('moved', 'Inspect startup logs', now + 6);
          topics.push(child);
          threadCards.push(card(child, 1, 'Inspect startup logs'));
        }
        const target = url.searchParams.get('topic');
        const mainMessages = mainExists ? [
          item('main', 'earlier', now - 86400, 'human', 'Can you check the Mac download?'),
          item('main', 'reply', now - 14, 'agent', 'The Mac download still opens.'),
        ] : [];
        const threadMessages = [
          ...Array.from({ length: 12 }, (_, index) => item('release', `earlier-${index}`, now - 3600 + index,
            index % 2 ? 'agent' : 'human', index % 2 ? 'Added to the release checklist.' : 'Add this item to the release checklist.')),
          item('release', 'r1', now - 20, 'unknown', 'Check the release checklist.'),
          item('release', 'r2', now - 1, 'agent', richReply),
          item('installer', 'i1', now - 40, 'agent', 'Checking the Windows installer.'),
        ];
        if (arrivals) threadMessages.push(item('installer', 'i2', now + 1, 'agent', 'The installer passed startup.'));
        // A new thread is served from its log row first, then from its transcript.
        const first = sent.find(message => message.session === 'fresh');
        const echoes = showReceipts ? sent.filter(message => message !== first && message.session === (target || 'main')) : [];
        if (first) threadMessages.push(transcript ? { ...first, id: 'uuid-1', time: first.time + 3 }
          : { ...first, id: 'fresh:opening', stand_in: true });
        const messages = target ? threadMessages.filter(message => message.session === target) : [...mainMessages, ...threadCards];
        return json({ main_id: mainExists ? 'main' : '', topics, threads: threadCards,
          items: [...messages, ...echoes], next_cursor: null });
      }
      if (/\/agent\/(?:send|dispatch)$/.test(path)) {
        const body = route.request().postDataJSON();
        posts.push(body);
        if (reject) return json({ error: 'This chat could not accept the message.' }, 409);
        const session = body.conversation === 'thread' ? 'fresh' : body.session_id || 'main';
        if (session === 'fresh') startedThread = true;
        if (session === 'main') mainExists = true;
        const receipt = now + 10 + sent.length;
        sent.push(item(session, `send-${receipt}`, receipt, 'human', body.message || body.task, receipt));
        const queued = waiting && session === 'main';
        return json({ ok: true, session_id: session, queued, timeline_send_at: receipt,
          waiting_message_id: queued ? 'wait-2' : '' });
      }
      if (path.endsWith('/split-send/main/read')) {
        const includeText = route.request().postDataJSON().include_waiting_text;
        const records = waiting ? [{ id: 'wait-1', ...(includeText || moved ? { text: 'Inspect startup logs' } : {}),
          phase: moved ? 'moved' : 'waiting', child: moved ? 'moved' : '' }] : [];
        if (waiting && !showReceipts && sent.some(item => item.session === 'main' && item.text === sentText)) {
          // A live wait's ID is sufficient to attach the action to its accepted echo.
          records.push({ id: 'wait-2', phase: 'waiting' });
        }
        return json({ items: records });
      }
      if (path.endsWith('/split-send/main')) {
        assert.deepEqual(route.request().postDataJSON(), { id: 'wait-1', action: 'move' });
        moved = true;
        return json({ id: 'wait-1', text: 'Inspect startup logs', phase: 'moved', child: 'moved' });
      }
      return route.abort();
    });
    await page.goto(origin);
    await page.waitForFunction(() => typeof window.openProjectModal === 'function' && document.querySelector('[data-id="smoke_alpha"]'));
    await page.evaluate(pid => window.openProjectModal(pid), project.id);
    await page.waitForFunction(pid => conversationsCache[pid]?.length > 0, project.id);
    await page.evaluate(pid => window.openConversation(pid, 'native-main', 'main', false), project.id);
    await page.getByText('Classic working notes for main').first().waitFor();
    assert.equal(timelineGets, 0, 'Classic does not load the hybrid feed');

    await page.evaluate(({ pid, at, phone }) => {
      localStorage.setItem('mc_timeline_seen:' + JSON.stringify([pid, 'global:elm']), String(at));
      window.setConversationView('timeline');
      if (phone) window.openConversation(pid, 'native-main', 'main', false);
      // A wide window opens the project's lead by itself.
    }, { pid: project.id, at: now - 5, phone });
    const panel = page.locator('mc-agent-timeline');
    const main = panel.getByRole('region', { name: 'Main chat', includeHidden: true });
    const thread = panel.getByRole('region', { name: 'Thread', exact: true });
    await main.getByText('The Mac download still opens.').waitFor();
    await main.getByText('New since you left').waitFor();
    const rail = page.locator('.agent-3pane .agent-rail');
    assert.equal(await rail.count(), phone ? 0 : 1, 'a wide window keeps its chat list');
    if (!phone) {
      assert.equal(await main.locator('.timeline-header strong').first().textContent(), 'Elm');
      assert.equal(await main.getByRole('button', { name: 'Back to chats' }).isVisible(), false);
      // A default-size window has room for one pane beside the list.
      await main.getByRole('button', { name: /Windows startup/ }).click();
      await thread.getByRole('textbox', { name: 'Reply in this thread' }).waitFor();
      assert.equal(await main.isVisible(), false, 'a narrow pane shows the thread alone');
      await thread.getByRole('button', { name: 'Back to Main' }).click();
      await main.getByText('The Mac download still opens.').waitFor();
      await page.evaluate(pid => window.toggleModalMaximize(pid), project.id);
      await page.waitForFunction(() => document.querySelector('mc-agent-timeline')?.clientWidth >= 720);
    }
    assert.equal(await panel.locator('.timeline-topics, .timeline-chip').count(), 0);
    assert.equal(await main.getByText('1 new', { exact: true }).count(), 0);
    assert.equal(await panel.evaluate(el => el.scrollWidth - el.clientWidth), 0);
    const cutOff = () => panel.evaluate(el => [...el.querySelectorAll('.timeline-pane')].flatMap(pane => {
      const edge = Math.min(pane.getBoundingClientRect().right, el.getBoundingClientRect().right) + 1;
      return [...pane.querySelectorAll('.timeline-card time, .timeline-header button, .timeline-composer button[type="submit"], .timeline-message')]
        .filter(node => node.offsetWidth && node.getBoundingClientRect().right > edge)
        .map(node => node.className || node.textContent);
    }));
    await main.locator('.timeline-card strong').evaluateAll(names => {
      for (const name of names) name.textContent = 'A thread name that is far too long to fit on one line of a phone or a narrow window';
    });
    assert.deepEqual(await cutOff(), [], 'long thread names stay inside Main');
    const mainShot = process.argv[phone ? 2 : 5];
    if (mainShot) await page.screenshot({ path: mainShot, scale: 'css' });
    const mainBox = main.getByRole('textbox', { name: 'Message Elm' });
    const oneRow = await mainBox.evaluate(el => el.offsetHeight);
    assert.ok(oneRow >= 40 && oneRow <= 46, `one row: ${oneRow}px`);
    await mainBox.fill('First line\nSecond line\nThird line');
    assert.ok(await mainBox.evaluate(el => el.offsetHeight) > oneRow + 30);
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.equal(await mainBox.inputValue(), 'First line\nSecond line\nThird line');
    await mainBox.fill('one');
    assert.equal(await mainBox.evaluate(el => el.offsetHeight), oneRow);
    await mainBox.fill(sentText);
    await main.getByRole('button', { name: '1 thread waiting for you' }).click();
    const threadBox = thread.getByRole('textbox', { name: 'Reply in this thread' });
    await thread.getByText('When should the release go out?').waitFor();
    assert.ok(await threadBox.evaluate(el => el.offsetHeight) <= 46, 'the empty thread box is one row');
    await thread.locator('img.agent-img-ok').waitFor();
    await thread.locator('.mermaid-block svg').waitFor();
    assert.equal(await thread.locator('.hl-bold').first().textContent(), 'release checklist');
    assert.equal(await thread.locator('table td').first().textContent(), 'Windows');
    assert.match(await thread.getByRole('link', { name: 'Download checklist' }).getAttribute('href'), /api\/serve-file/);
    assert.equal(await thread.locator('article.is-human.is-unknown').count(), 1);
    assert.equal(await main.isVisible(), !phone);
    const paneTitle = thread.locator('[data-pane-title]');
    const shortTitle = await paneTitle.textContent();
    await paneTitle.evaluate(el => { el.textContent = 'A thread name that is far too long for the header of a narrow window'; });
    assert.deepEqual(await cutOff(), [], 'the open thread and its buttons fit the window');
    await paneTitle.evaluate((el, name) => { el.textContent = name; }, shortTitle);
    if (phone && process.argv[3]) await page.screenshot({ path: process.argv[3], scale: 'css' });
    if (!phone && process.argv[4]) await page.screenshot({ path: process.argv[4], scale: 'css' });
    const threadScroll = thread.locator('.timeline-scroll');
    const position = () => threadScroll.evaluate(el => ({ top: el.scrollTop, remaining: el.scrollHeight - el.clientHeight - el.scrollTop }));
    assert.ok((await position()).remaining < 48, 'thread opens at the newest message');
    await threadScroll.evaluate(async el => {
      el.scrollTop = 64;
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    });
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.ok(Math.abs((await position()).top - 64) < 4, 'modal refresh preserves the reading position');
    await threadBox.fill('Release draft');
    arrivals++;
    if (phone) {
      await thread.getByRole('button', { name: 'Answer in chat' }).click();
      await page.getByText('Classic working notes for release').first().waitFor();
      await page.evaluate(() => history.back());
      await threadBox.waitFor();
      assert.equal(await threadBox.inputValue(), 'Release draft');
    } else {
      await main.getByText('The installer passed startup.', { exact: false }).waitFor();
      assert.equal(await mainBox.inputValue(), sentText);
      assert.equal(await main.locator('.timeline-card').last().getAttribute('data-thread'), 'installer');
      await main.getByRole('button', { name: 'Send message' }).click();
      await main.getByText(sentText, { exact: true }).waitFor();
      assert.equal(posts.at(-1).main_id, 'main');
      assert.equal(await threadBox.inputValue(), 'Release draft');
      await mainBox.fill(sentText);
      await thread.getByRole('button', { name: 'Show work' }).click();
      await page.getByText('Classic working notes for release').first().waitFor();
      await page.getByRole('button', { name: 'Back to conversation', exact: false }).click();
      await threadBox.waitFor();
      assert.equal(await mainBox.inputValue(), sentText);
      assert.equal(await threadBox.inputValue(), 'Release draft');
    }
    await thread.getByRole('button', { name: 'Continue', exact: true }).click();
    await thread.locator('.timeline-message-text').getByText('Continue', { exact: true }).waitFor();
    assert.equal(await threadBox.inputValue(), 'Release draft');
    assert.deepEqual(posts.at(-1), { message: 'Continue', session_id: 'release', require_existing: true, send_mode: 'queue' });
    if (phone) await page.evaluate(() => history.back());
    else await thread.getByRole('button', { name: 'Back to Main' }).click();
    await mainBox.waitFor();
    assert.equal(await mainBox.inputValue(), sentText);
    await main.getByText('The installer passed startup.', { exact: false }).waitFor();
    await main.getByText('1 new', { exact: true }).waitFor();
    reject = true;
    await main.getByRole('button', { name: 'Send message' }).click();
    await main.getByText('This chat could not accept the message.').waitFor();
    assert.equal(await mainBox.inputValue(), sentText);
    reject = false;
    waiting = true;
    await main.getByRole('button', { name: 'Send message' }).click();
    await main.locator('article').filter({ hasText: sentText })
      .getByText('Waiting for its turn', { exact: true }).waitFor();
    assert.deepEqual(posts.at(-1), { task: sentText, character: 'global:elm', source: 'ui', conversation: 'main', main_id: 'main' });
    await page.evaluate(pid => window.refreshModalById(pid), project.id);
    assert.equal(await mainBox.inputValue(), '');
    await main.locator('[data-split-message="wait-2"]').getByRole('button', { name: 'Move to its own thread' }).waitFor();
    showReceipts = true;
    await main.locator('article').filter({ hasText: sentText })
      .getByText('Waiting for its turn', { exact: true }).waitFor({ state: 'detached' });
    assert.equal(await main.locator('.timeline-message-text').getByText(sentText, { exact: true }).count(), phone ? 1 : 2);
    await main.getByRole('status', { name: 'Elm is working' }).waitFor();
    await main.locator('[data-split-message="wait-1"]').getByRole('button', { name: 'Move to its own thread' }).click();
    await main.getByRole('button', { name: /Inspect startup logs/ }).last().waitFor();
    await main.locator('[data-split-message="wait-1"]').waitFor({ state: 'detached' });
    assert.equal(await main.getByText('Moved to a new chat').count(), 0, 'a moved message is only its thread card');
    await main.getByRole('button', { name: 'Threads', exact: true }).click();
    const directory = panel.getByRole('region', { name: 'Threads', exact: true });
    await directory.getByRole('searchbox').fill('windows');
    assert.equal(await directory.locator('.timeline-card').count(), 1);
    await directory.getByRole('button', { name: 'Back to Main' }).click();
    await main.getByRole('button', { name: 'New thread' }).click();
    await threadBox.pressSequentially('Check the build artifacts');
    const prior = posts.length;
    assert.equal(startedThread, false);
    await thread.getByRole('button', { name: 'Send message' }).click();
    await thread.locator('.timeline-message-text').getByText('Check the build artifacts').waitFor();
    await thread.locator('[data-item*="fresh:opening"]').waitFor();
    await thread.getByText('Reading build.log', { exact: true }).waitFor();
    transcript = true;
    await thread.locator('[data-item*="uuid-1"]').waitFor();
    assert.equal(await thread.locator('.timeline-message-text').getByText('Check the build artifacts').count(), 1,
      'the first message of a new thread shows once');
    assert.equal(posts.length, prior + 1);
    assert.deepEqual(posts.at(-1), {
      task: 'Check the build artifacts', character: 'global:elm', source: 'ui', conversation: 'thread',
      typed: { pasted: [] },
    });
    await thread.getByRole('button', { name: 'Back to Main' }).click();
    mainExists = false;
    await main.getByText('The Mac download still opens.').waitFor({ state: 'detached' });
    await mainBox.fill('Start a new Main chat');
    await main.getByRole('button', { name: 'Send message' }).click();
    await main.locator('.timeline-message-text').getByText('Start a new Main chat', { exact: true }).waitFor();
    assert.equal(posts.at(-1).main_id, '');

    const mainId = await mainBox.getAttribute('id');
    assert.match(mainId, /^timeline-draft-/);
    await checkTextControls(page, main, mainBox);
    assert.equal(await main.getByRole('button', { name: 'Take a photo' }).count(), phone ? 1 : 0);
    await pickAttachment(page, main, 'main.png');
    const preview = '.agent-image-preview';
    await main.locator(preview).waitFor();
    await main.locator('.create-preview-remove').click();
    await main.locator(preview).waitFor({ state: 'detached' });
    await pickAttachment(page, main, 'main.png');
    await main.locator(preview).waitFor();
    await main.getByRole('button', { name: /Windows startup/ }).click();
    await threadBox.waitFor();
    const threadId = await threadBox.getAttribute('id');
    assert.match(threadId, /^timeline-draft-/);
    assert.notEqual(threadId, mainId);
    assert.equal(await thread.locator(preview).count(), 0);
    assert.equal(await thread.getByRole('button', { name: 'Take a photo' }).count(), phone ? 1 : 0);
    await pickAttachment(page, thread, 'thread.png');
    await thread.locator(preview).waitFor();
    await threadBox.pressSequentially('Check this image');
    const beforeUpload = posts.length;
    await thread.getByRole('button', { name: 'Send message' }).click();
    await thread.locator('[data-send-error]').getByText('The server did not take "thread.png": disk full.').waitFor();
    assert.equal(posts.length, beforeUpload);
    assert.equal(await threadBox.inputValue(), 'Check this image');
    await thread.locator(preview).waitFor();
    uploads = true;
    await thread.getByRole('button', { name: 'Send message' }).click();
    await thread.locator(preview).waitFor({ state: 'detached' });
    await thread.getByText('Check this image', { exact: true }).waitFor();
    assert.equal(await threadBox.inputValue(), '');
    assert.deepEqual(posts.at(-1), {
      message: 'Check this image\n\n[Screenshot: /smoke/uploads/thread.png]', session_id: 'installer',
      require_existing: true, send_mode: 'queue', typed: { pasted: [] },
    });
    await checkTextControls(page, thread, threadBox);
    await thread.getByRole('button', { name: 'Back to Main' }).click();
    await main.locator(preview).waitFor();
    assert.equal(await mainBox.inputValue(), '');
    assert.equal(await mainBox.getAttribute('id'), mainId);
    uploads = false;
    await mainBox.fill('Main with a file');
    const afterThread = posts.length;
    await main.getByRole('button', { name: 'Send message' }).click();
    await main.locator('[data-send-error]').getByText('The server did not take "main.png": disk full.').waitFor();
    assert.equal(posts.length, afterThread);
    assert.equal(await mainBox.inputValue(), 'Main with a file');
    await main.locator(preview).waitFor();
    uploads = true;
    await mainBox.fill('');
    await main.getByRole('button', { name: 'Send message' }).click();
    await main.locator(preview).waitFor({ state: 'detached' });
    await page.waitForFunction(() => !document.querySelector('.timeline-main textarea')?.readOnly);
    assert.deepEqual(posts.at(-1), {
      task: '[Screenshot: /smoke/uploads/main.png]', character: 'global:elm',
      source: 'ui', conversation: 'main', main_id: 'main',
    });
    if (phone) {
      await main.getByRole('button', { name: 'Back to chats' }).click();
      await panel.waitFor({ state: 'detached' });
      await page.locator('.conv-row').first().waitFor();
    } else {
      await page.evaluate(pid => window.setRailMode(pid, 'channel'), project.id);
      await rail.getByRole('button', { name: /New conversation/ }).click();
      await panel.waitFor({ state: 'detached' });
      await page.evaluate(pid => window.refreshModalById(pid), project.id);
      assert.equal(await panel.count(), 0, 'a refresh leaves the blank composer open');
      await rail.locator('.channel-row').first().click();
      await mainBox.waitFor();
    }
    assert.deepEqual(errors, []);
    console.log(`PASS ${width}px: Main and thread emoji, attach, mic, failed upload and retry. Classic, cards, Back, draft isolation, typed provenance, quick reply, Split Send, directory and new thread also passed.`);
    await page.close();
  }
} finally {
  await browser.close();
}
