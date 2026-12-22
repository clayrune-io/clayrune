#!/usr/bin/env node
// The Copy button on a code block: this checkout's real page, a restored and a
// live reply, a desktop and a phone (touch), with and without the clipboard API.
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const files = loadStaticJsCss(root);
const html = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const shots = resolve(root, '_scratch/code-block-copy');
mkdirSync(shots, { recursive: true });

const pid = 'codecopy';
const project = { id: pid, name: 'Code copy smoke', status: 'active', domain: 'general',
  emoji: 'C', description: '', summary: '', current_task: '', next_action: '',
  activity_log: [], backlog: [], project_path: '/smoke', provider: 'claude',
  use_streaming_agent: true, display_order: 0 };
const first = 'def f(x):\n    if x < 1 and "a" != \'b\':\n\n\t\treturn `x`  # <b>&amp;</b>\n    # ' + 'long '.repeat(40) + 'end';
const second = '┌──┐\n│ok│\n└──┘\n| a | b |\n> quoted\n[tool: Bash]';
const reply = 'Before.\n```python\n' + first + '\n```\nBetween.\n- item\n  ```\n' +
  second.split('\n').map(l => '  ' + l).join('\n') + '\n  ```\nAfter.\n```js\nnever closed';
const want = [first, second];

const browser = await chromium.launch({ headless: true });
try {
  for (const device of ['desktop', 'phone']) {
    for (const origin of ['https://copy.smoke.test', 'http://copy.smoke.test']) {
      const context = await browser.newContext(device === 'phone'
        ? { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 }
        : { viewport: { width: 1440, height: 1000 } });
      const secure = origin.startsWith('https');
      if (secure) await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', e => errors.push(e.message));
      await page.route('**/*', route => {
        const url = new URL(route.request().url());
        if (route.request().resourceType() === 'script' && url.origin !== origin) {
          return route.fulfill({ contentType: 'text/javascript', body: 'export default {initialize(){}};' });
        }
        if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
        if (files[url.pathname]) return route.fulfill({ contentType: files[url.pathname][0], body: files[url.pathname][1] });
        const stubs = { '/api/projects': [project], '/api/config': {},
          '/api/engine/preferences': { providers: [] }, '/api/characters': [],
          [`/api/project/${pid}/agent/status`]: { sessions: [] } };
        if (url.pathname in stubs) return route.fulfill({ contentType: 'application/json', body: JSON.stringify(stubs[url.pathname]) });
        return route.abort();
      });
      await page.goto(origin + '/');
      await page.waitForFunction(() => window.appendAgentLine && window.openProjectModal);
      assert.equal(await page.evaluate(() => !!navigator.clipboard), secure, 'plain http has no clipboard API');
      // What reached the clipboard: "copy" fires for the old way only.
      await page.evaluate(() => document.addEventListener('copy', () => {
        const box = document.activeElement;
        window.__copied = box.value.slice(box.selectionStart, box.selectionEnd);
      }));
      for (const mode of ['restored', 'live']) {
        const label = `${device}/${secure ? 'https' : 'http'}/${mode}`;
        const sid = `copy-${mode}`;
        await page.evaluate(({ pid, sid, mode, reply }) => {
          closeModalById(pid);
          const rec = { projectId: pid, sessionId: sid, task: 'Copy', status: 'completed', provider: 'claude', startedAt: new Date().toISOString() };
          agentHistory.unshift(rec); agentStatusCache[sid] = { ...rec };
          agentOutputBuffers[sid] = mode === 'live' ? [] : [reply];
          agentOutputTimestamps[sid] = []; activeAgentTab[pid] = sid;
          openProjectModal(pid); activeAgentTab[pid] = sid; refreshModal();
          if (mode === 'live') { agentOutputBuffers[sid].push(reply); appendAgentLine(sid, reply, false); }
        }, { pid, sid, mode, reply });
        const out = page.locator(`#agent-output-${sid}`);
        const buttons = out.locator('.code-copy');
        await buttons.first().waitFor();
        assert.equal(await buttons.count(), want.length, `${label}: one button per closed block`);
        for (let i = 0; i < want.length; i++) {
          await page.evaluate(() => { window.__copied = null; });
          const button = buttons.nth(i);
          if (device === 'phone') await button.tap(); else await button.click();
          await page.waitForFunction(b => b.dataset.label === 'Copied', await button.elementHandle(), { timeout: 5000 });
          const got = secure ? await page.evaluate(() => navigator.clipboard.readText()) : await page.evaluate(() => window.__copied);
          assert.equal(got.replace(/\r\n/g, '\n'), want[i], `${label}: block ${i} copied exactly`);
        }
        const geometry = await buttons.first().evaluate(b => {
          const code = b.parentElement.querySelector('.hl-codeblock'), box = b.getBoundingClientRect();
          code.scrollLeft = 300;
          return { scrolled: code.scrollLeft, moved: b.getBoundingClientRect().left - box.left,
            right: box.right, width: innerWidth, page: document.documentElement.scrollWidth,
            text: b.closest('.agent-line').textContent };
        });
        assert(geometry.scrolled > 0 && geometry.moved === 0, `${label}: long code scrolls under a fixed button`);
        assert(geometry.right <= geometry.width && geometry.page <= geometry.width, `${label}: fits the screen`);
        assert.equal(geometry.text, first, `${label}: the button adds no words to the text`);
        if (secure) await out.screenshot({ path: resolve(shots, `${device}-${mode}.png`) });
        console.log(`PASS ${label}`);
      }
      assert.deepEqual(errors.filter(e => !/fetch|aborted|EventSource/i.test(e)), []);
      await context.close();
    }
  }
} finally { await browser.close(); }
