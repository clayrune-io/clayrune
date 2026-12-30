// Exercise each composer through the dashboard and inspect the actual requests.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium, devices } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const origin = 'https://timeline-run-controls.smoke.test';
const root = fileURLToPath(new URL('../../', import.meta.url));
const assets = loadStaticJsCss(root, { lazyDesk: true });
const html = readFileSync(join(root, 'static/index.html'), 'utf8');
const [fixture] = JSON.parse(readFileSync(new URL('./fixtures/projects.json', import.meta.url), 'utf8'));
const project = { ...fixture, project_path: '/smoke/project',
  name: 'Studio Release and Distribution Project with a Long Name', default_character: 'global:elm' };
const character = { name: 'elm', scope: 'global', agent_name: 'Elm' };
const now = Date.now() / 1000;
const titles = { main: 'Main chat', thread: 'Release checklist', run: 'Check the download links' };
const chats = Object.entries(titles).map(([sid, title]) => ({
  claude_session_id: `native-${sid}`, mc_session_id: sid, label: title, first_user: title,
  character, turns: 2, trigger_type: sid === 'run' ? 'dispatch' : 'manual', task: title,
}));
const shotDir = process.argv[2];
const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jA14AAAAASUVORK5CYII=', 'base64');

const browser = await chromium.launch();
try {
  for (const width of [412, 1280]) {
    const phone = width === 412;
    const page = await browser.newPage({ ...(phone ? devices['Pixel 7'] : {}), viewport: { width, height: 915 } });
    page.setDefaultTimeout(12000);
    const working = new Set(['thread', 'run']);
    const posts = [], errors = [];
    let refuse = true, uploads = 0;
    page.on('pageerror', error => {
      if (!error.message.includes('cdn.jsdelivr.net/npm/mermaid')) errors.push(error.message);
    });
    await page.route('**/*', route => {
      const { origin: host, pathname, searchParams } = new URL(route.request().url());
      if (host !== origin) return route.abort();
      if (pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
      const asset = assets[pathname];
      if (asset) return route.fulfill({ contentType: asset[0], body: asset[1] });
      const json = (value, status = 200) => route.fulfill({ json: value, status });
      if (pathname === '/api/config') return json({ walkthrough_done: true, setup_completed: true });
      if (pathname === '/api/projects') return json([project]);
      if (pathname.endsWith('/conversations')) return json(chats);
      if (pathname.endsWith('/agent/status')) return json({ sessions: [] });
      if (pathname.endsWith('/browser/status')) return json({ sessions: [{ session_id: 'browser-1', status: 'running' }] });
      if (pathname.endsWith('/agent/log') || pathname === '/api/characters') return json([]);
      if (pathname === '/api/agent/upload-image') {
        uploads++;
        return json({ ok: true, path: '/smoke/uploads/proof.png' });
      }
      if (pathname.endsWith('/agent-timeline')) {
        const topic = sid => ({ id: sid, session: sid, native_id: `native-${sid}`, provider: sid === 'run' ? 'codex' : 'claude',
          title: titles[sid], time: now, working: working.has(sid), live: working.has(sid), run: sid === 'run',
          step: { main: 'Reviewing the release notes', thread: 'Checking the Windows installer', run: 'Checking download links' }[sid] });
        const message = (sid, who, text) => ({ id: `opening-${sid}`, session: sid, topic_id: sid, who, text, time: now });
        const card = { ...topic('thread'), id: 'thread:thread', topic_id: 'thread', kind: 'thread', who: 'human',
          latest_line: 'Check the Windows installer before the release.', message_count: 1 };
        const target = searchParams.get('topic');
        const items = target === 'run' ? [message('run', 'task', titles.run)]
          : target === 'thread' ? [message('thread', 'human', card.latest_line)]
            : [message('main', 'human', 'Review the release notes and check the installer.'), card];
        return json({ main_id: 'main', next_cursor: null, items, threads: [card],
          topics: [topic('main'), topic('thread'), ...(searchParams.get('run') === 'run' ? [topic('run')] : [])] });
      }
      if (pathname.endsWith('/agent/stop')) {
        const body = route.request().postDataJSON();
        posts.push(['stop', body]);
        working.delete(body.session_id);
        return json({ ok: true });
      }
      if (pathname.endsWith('/agent/send')) {
        const body = route.request().postDataJSON();
        posts.push(['send', body]);
        return refuse ? json({ ok: false, error: 'Interrupt was refused' }, 409)
          : json({ ok: true, session_id: body.session_id });
      }
      if (pathname.endsWith('/agent/dispatch')) posts.push(['dispatch', route.request().postDataJSON()]);
      return route.abort();
    });
    await page.goto(origin);
    await page.waitForFunction(pid => typeof window.openProjectModal === 'function' && document.querySelector(`[data-id="${pid}"]`), project.id);
    await page.evaluate(pid => { window.setConversationView('timeline'); window.openProjectModal(pid); }, project.id);
    await page.waitForFunction(pid => conversationsCache[pid]?.length > 0, project.id);
    if (phone) await page.evaluate(pid => window.openConversation(pid, 'native-main', 'main', false), project.id);
    else await page.getByRole('button', { name: 'Maximize', exact: true }).click();

    const panel = page.locator('mc-agent-timeline');
    const main = panel.locator('.timeline-main');
    const detail = panel.locator('.timeline-side');
    const stop = pane => pane.getByRole('button', { name: 'Stop', exact: true });
    const interrupt = pane => pane.getByRole('button', { name: phone ? 'Interrupt and send' : 'Interrupt', exact: true });
    const lastPayload = () => {
      const [action, { typed, ...body }] = posts.at(-1);
      return [action, body];
    };
    const reload = () => panel.evaluate(el => el.main.reload());
    const snap = async label => {
      if (!shotDir) return;
      await page.locator('.project-browser-count:visible').filter({ hasText: /^1$/ }).waitFor();
      await page.screenshot({ path: join(shotDir, `${label}-${width}.png`), scale: 'css' });
    };
    await main.getByText('Review the release notes and check the installer.').waitFor();
    const composer = main.locator('form');
    const box = main.locator('.timeline-input');
    const feed = main.locator('.timeline-scroll');
    const gap = () => feed.evaluate(el => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight));
    await page.addStyleTag({ content: '.timeline-main .timeline-scroll::before { content: ""; display: block; flex: none; height: 1500px; }' });
    await feed.evaluate(el => { el.scrollTop = el.scrollHeight; });
    const idleBox = await box.boundingBox();
    const idleHeight = (await composer.boundingBox()).height;
    assert.equal(await main.locator('.timeline-run-controls').isVisible(), false, 'no empty row while idle');
    assert.equal(await stop(main).count(), 0);
    assert.equal(await interrupt(main).count(), 0);
    working.add('main');
    await reload();
    await interrupt(main).waitFor();
    assert.deepEqual(await box.boundingBox(), idleBox, 'working controls do not move the message box');
    assert.ok((await composer.boundingBox()).height >= idleHeight + 36, 'the row takes space only while working');
    assert.ok(await feed.evaluate(el => el.scrollHeight > el.clientHeight + 500), 'the feed scrolls');
    assert.ok(await gap() <= 1, `the newest message stays in view, ${await gap()}px below`);
    await snap('main-working');

    const mainBox = main.locator('textarea');
    const threadBox = detail.locator('textarea');
    await mainBox.fill('Main draft');
    await main.getByRole('button', { name: /Release checklist/ }).click();
    await stop(detail).waitFor();
    await detail.getByText('Check the Windows installer before the release.', { exact: true }).waitFor();
    await threadBox.fill('Thread draft');
    await snap('thread-working');
    await interrupt(detail).click();
    await detail.getByText('Interrupt was refused').waitFor();
    assert.equal(await threadBox.inputValue(), 'Thread draft');
    assert.equal(await mainBox.inputValue(), 'Main draft');
    assert.deepEqual(lastPayload(), ['send', { session_id: 'thread', require_existing: true, message: 'Thread draft',
      send_mode: 'interrupt', ...(phone && { client: 'mobile' }) }]);

    await stop(detail).click();
    await detail.locator('[data-run-actions]').waitFor({ state: 'hidden' });
    assert.deepEqual(posts.at(-1), ['stop', { session_id: 'thread' }]);
    assert.equal(await threadBox.inputValue(), 'Thread draft');
    if (phone) await detail.getByRole('button', { name: 'Back to Main' }).click();
    await stop(main).waitFor();
    await stop(main).click();
    await main.locator('[data-run-actions]').waitFor({ state: 'hidden' });
    assert.deepEqual(posts.at(-1), ['stop', { session_id: 'main' }]);
    assert.equal(await mainBox.inputValue(), 'Main draft');

    working.add('main');
    await reload();
    const chooser = page.waitForEvent('filechooser');
    await main.getByRole('button', { name: 'Attach files', exact: true }).click();
    await (await chooser).setFiles({ name: 'proof.png', mimeType: 'image/png', buffer: image });
    await interrupt(main).click();
    await main.getByText('Interrupt was refused').waitFor();
    assert.equal(await mainBox.inputValue(), 'Main draft');
    await main.locator('.agent-image-previews').waitFor();
    const failed = lastPayload();
    assert.equal(failed[0], 'send');
    assert.equal(failed[1].session_id, 'main');
    assert.equal(failed[1].send_mode, 'interrupt');
    assert.match(failed[1].message, /Main draft[\s\S]*\/smoke\/uploads\/proof\.png/);
    refuse = false;
    await interrupt(main).click();
    await main.locator('.timeline-message-text').getByText('Main draft', { exact: false }).waitFor();
    assert.deepEqual(lastPayload(), failed, 'retry sends the same text and uploaded attachment');
    assert.equal(uploads, 1);
    assert.equal(await mainBox.inputValue(), '');
    assert.equal(await main.locator('.agent-image-previews').count(), 0);

    if (phone) await main.getByRole('button', { name: 'Back to chats' }).click();
    await page.getByRole('tab', { name: 'Chats', exact: true }).click();
    await page.locator('.conv-row').filter({ hasText: titles.run }).locator('.conv-main').click();
    await detail.getByText(titles.run, { exact: true }).last().waitFor();
    await threadBox.fill('Run draft');
    await interrupt(detail).click();
    await detail.getByText('Run draft', { exact: true }).waitFor();
    assert.deepEqual(lastPayload(), ['send', { session_id: 'run', require_existing: true, message: 'Run draft',
      send_mode: 'interrupt', ...(phone && { client: 'mobile' }) }]);
    await stop(detail).click();
    await detail.locator('[data-run-actions]').waitFor({ state: 'hidden' });
    assert.deepEqual(posts.at(-1), ['stop', { session_id: 'run' }]);
    assert.deepEqual(posts.map(([action, body]) => `${action}:${body.session_id}`),
      ['send:thread', 'stop:thread', 'stop:main', 'send:main', 'send:main', 'send:run', 'stop:run']);
    assert.deepEqual(errors, []);
    await page.close();
    console.log(`PASS ${width}px: stop and interrupt target Main, thread, and automatic run independently; failed interrupt preserves text and files; no row while idle; message box stays put.`);
  }
} finally {
  await browser.close();
}
