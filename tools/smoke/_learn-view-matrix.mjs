import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { serverWrites } from './_learn-server-writes.mjs';

const lessons = {
  floor: 9, 'main-agent': 4, 'more-chats': 3, 'side-by-side': 3,
  'handing-over': 3, 'agent-needs-you': 4, backlog: 5, workflows: 4, timer: 4, 'workflow-run': 7,
};
const sel = {
  '#pfd-character': 'project:helper',
  '#claydo-save-provider': 'codex',
  '#claydo-save-model': 'gpt-6-codex',
};
const text = {
  '#wfb-name': 'Morning check',
  '.wfb-prompt': 'List two things to fix today.',
  '#sched-task': 'Check the order list',
};

// Act on the actual control beneath the lesson's outline. Forms need real
// input, and the gesture steps also have explicit keyboard/touch controls.
async function useCue(page, cue, lesson, step) {
  const { x, y, id, tag, css, inputType } = cue;
  const fallback = page.locator('#lrn-bubble [data-lrn="fallback"]:visible').first();
  if (lesson === 'floor' && [2, 8].includes(step)) {
    await page.locator('#lrn-bubble [data-lrn="hire"]:visible').click();
  } else if (lesson === 'workflows' && [1, 2].includes(step)) {
    await fallback.click();
  } else if (lesson === 'workflow-run' && step === 4) {
    await page.locator('.wfrp-options button:visible').first().click({ timeout: 6000 });
  } else if (tag === 'SELECT') {
    const box = page.locator(id ? `#${id}` : '.composer-character-row select:visible').first();
    await box.selectOption(sel['#' + id] || 'project:planner');
  } else if (tag === 'TEXTAREA' || tag === 'INPUT' && inputType === 'text') {
    const field = page.locator(id ? `#${id}` : '.wfb-prompt:visible').first();
    await field.fill(text['#' + id] || text[css] || 'Check the order list');
  } else {
    await page.mouse.click(x, y);
  }
}

const readState = page => page.evaluate(() => ({
  state: window.LearnEngine.state,
  bubble: document.querySelector('#lrn-bubble')?.innerText,
}));

async function waitForStep(page, step) {
  await page.waitForFunction(step => {
    const state = window.LearnEngine.state;
    return state?.step === step && state.phase === 'active';
  }, step, { timeout: 8000 });
}

async function cueFor(page, previous) {
  return (await page.waitForFunction(prior => {
    const state = window.LearnEngine.state;
    if (!state || ['preparing', 'acknowledged'].includes(state.phase)) return false;
    if (state.phase !== 'active') return state;
    const outline = document.getElementById('lrn-outline');
    const back = document.querySelector('#lrn-bubble [data-lrn^="back-"]');
    const target = outline && !outline.hidden ? outline : back;
    if (!target) return false;
    const { x, y, width, height } = target.getBoundingClientRect();
    if (width < 3 || height < 3) return false;
    const px = x + width / 2, py = y + height / 2;
    const hit = document.elementFromPoint(px, py);
    if (!hit) return false;
    const el = hit.closest('button, input, textarea, select, summary, [role="button"], .conv-row, .fl-fig') || hit;
    const cue = { x: px, y: py, id: el.id, tag: el.tagName, inputType: el.type,
      css: el.classList.item(0), step: state.step, phase: state.phase,
      key: [state.step, el.outerHTML.slice(0, 500), el.value, x, y].join('|') };
    return cue.key !== prior ? cue : false;
  }, previous, { timeout: 9000 })).jsonValue();
}

async function play(h, lesson, count, mode, width, capture = true) {
  const { page } = h;
  const shots = process.env.MC_LEARN_MATRIX_SHOTS;
  if (shots) mkdirSync(shots, { recursive: true });
  const shot = suffix => shots && capture && page.screenshot({ path: resolve(shots, `${mode}-${width}-${lesson}-${suffix}.png`) });
  const captured = new Set();
  let prior = '';
  try {
    for (let click = 0; click < 40; click++) {
      const cue = await cueFor(page, prior);
      if (cue.phase === 'completed') break;
      assert.equal(cue.phase, 'active', JSON.stringify(await readState(page)));
      prior = cue.key;
      if (!captured.has(cue.step)) {
        captured.add(cue.step);
        if (mode === 'timeline') await shot(String(cue.step + 1).padStart(2, '0'));
      }
      if (mode === 'timeline' && (lesson === 'main-agent' && cue.step === 3 ||
          lesson === 'more-chats' && cue.step === 0 || lesson === 'agent-needs-you' && cue.step === 0 ||
          lesson === 'handing-over' && cue.step === 0)) {
        if (!await page.locator('mc-agent-timeline:visible, .timeline-work-back:visible').count()) {
          assert.fail('The lesson opened Classic instead of Main chat and threads.');
        }
      }
      await useCue(page, cue, lesson, cue.step);
      if (lesson === 'more-chats' && cue.step === 0 && cue.css === 'btn-dispatch') {
        // The conversation rail can redraw while Dispatch settles. Treat the
        // first committed send as the action and open its saved chat if needed.
        await page.waitForFunction(() => LearnPractice.mainAgent.sessions().some(chat => !chat.seeded), null, { timeout: 5000 });
      }
      // The lesson resolves its cue on the next 250 ms tick. Wait for that
      // redraw before inspecting what now sits under the old outline.
      await page.waitForTimeout(320);
    }
    assert.equal((await readState(page)).state?.phase, 'completed', JSON.stringify(await readState(page)));
    assert.equal(captured.size, count, 'every step has a visible cue before the user acts');
    if (lesson === 'more-chats' && mode === 'classic') {
      assert.equal(await page.evaluate(() => LearnPractice.mainAgent.sessions().filter(chat => !chat.seeded).length), 1);
    }
  } catch (error) {
    await shot('failure');
    throw new Error(`${JSON.stringify(await readState(page))} after ${prior}: ${error.message}`, { cause: error });
  }
}

export function registerLearnViewMatrix(section, fixture) {
  for (const mode of ['timeline', 'classic']) {
    for (const width of [412, 1280]) {
      for (const [lesson, count] of Object.entries(lessons)) {
        section(`matrix-${mode}-${width}-${lesson}`, `${lesson}, ${mode}, ${width}`, async () => {
          const h = await fixture.open(width, {
            mc_conversation_view: mode,
            mc_side_menu: width === 412 ? 'grouped' : 'classic',
          });
          try {
            await h.page.evaluate(id => window.LearnEngine.start(id, 'smoke'), lesson + '-v1');
            await play(h, lesson, count, mode, width);
            await h.page.locator('#lrn-bubble [data-lrn="leave"]:visible').click();
            await h.page.waitForFunction(() => !window.LearnPractice.active);
            await h.page.evaluate(async () => {
              try { await fetch('/api/project/learn_practice/agent-timeline?agent=project:helper'); }
              catch (error) { if (error.name !== 'AbortError') throw error; }
            });
            assert.deepEqual(h.server.calls.filter(c => /learn_practice|learn-pip|learn-main|learn\.practice/.test(c.path + c.body)), []);
            assert.deepEqual(serverWrites(h), []);
            assert.deepEqual(fixture.errors(h), []);
            fixture.ok(`${count} steps, zero practice requests or writes on the wire and no script errors`);
          } finally { await h.ctx.close(); }
        });
      }
    }
  }
  section('matrix-practice-feed', 'Local timeline, paging and dispatch contract', async () => {
    const h = await fixture.open(1280, { mc_conversation_view: 'timeline' });
    try {
      await h.page.evaluate(() => window.LearnEngine.start('more-chats-v1', 'smoke'));
      const read = (suffix = '') => h.page.evaluate(async args => {
        const res = await fetch('/api/project/learn_practice/agent-timeline?' + args);
        return { status: res.status, ...await res.json() };
      }, 'agent=project:helper' + suffix);
      const dispatch = (conversation, task, main_id) => h.page.evaluate(async body => {
        const res = await fetch('/api/project/learn_practice/agent/dispatch', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        });
        return { status: res.status, ...await res.json() };
      }, { conversation, task, main_id, source: 'ui', character: 'project:helper' });
      const initial = await read();
      assert.equal(initial.status, 200);
      assert.ok(initial.main_id);
      await h.page.locator('.timeline-main [data-new]:visible').waitFor();
      const sent = await dispatch('main', 'Keep this in Main', initial.main_id);
      assert.equal(sent.session_id, initial.main_id);
      assert.equal((await dispatch('main', 'Refuse this stale send', 'old-id')).status, 409);
      const thread = await dispatch('thread', 'Keep this in a thread');
      assert.notEqual(thread.session_id, initial.main_id);
      const main = await read();
      assert.equal(main.main_id, initial.main_id);
      assert.equal(main.items.filter(item => item.text === 'Keep this in Main').length, 1);
      assert.ok(main.threads.some(card => card.topic_id === thread.session_id && card.message_count === 2));
      assert.ok(main.items.some(item => item.kind === 'thread' && item.topic_id === thread.session_id));
      const page1 = await read('&limit=1');
      assert.equal(page1.next_cursor.length, 4);
      const seen = [];
      let page = page1;
      while (page.next_cursor) {
        seen.push(...page.items.map(item => item.id + ':' + item.session));
        page = await read('&limit=1&before=' + encodeURIComponent(JSON.stringify(page.next_cursor)));
      }
      seen.push(...page.items.map(item => item.id + ':' + item.session));
      assert.deepEqual(seen, main.items.map(item => item.id + ':' + item.session));
      const detail = await read('&limit=1&topic=' + thread.session_id);
      assert.equal(detail.next_cursor.length, 3);
      assert.equal(detail.items[0].session, thread.session_id);
      assert.equal((await read('&before=%5B1,%22x%22,%22y%22,%22expired%22%5D')).code, 'feed_expired');
      assert.equal((await read('&before=bad')).status, 400);
      assert.deepEqual(serverWrites(h), []);
      assert.ok(!h.server.calls.some(call => call.path.includes('learn_practice')));
      assert.deepEqual(fixture.errors(h), []);
      fixture.ok('Main reuse, separate thread, both cursor shapes, expired cursor, safe routing');
    } finally { await h.ctx.close(); }
  });
  for (const width of [412, 1280]) {
    section(`matrix-switch-${width}`, `View changes and saved progress, ${width}`, async () => {
      const h = await fixture.open(width, {});
      try {
        const { page } = h;
        await page.evaluate(() => window.LearnEngine.start('more-chats-v1', 'smoke'));
        await waitForStep(page, 0);
        const initial = (await readState(page)).state;
        assert.equal(await page.locator('mc-agent-timeline:visible').count(), 0, 'Classic is the default');
        await page.evaluate(() => window.setConversationView('timeline'));
        await page.locator('.timeline-main [data-new]:visible').waitFor({ timeout: 6000 });
        assert.equal((await readState(page)).state.run, initial.run);
        await page.locator('.timeline-main [data-new]:visible').click();
        await page.locator('.timeline-side textarea:visible').fill('Write the outline');
        await page.locator('.timeline-side button[type="submit"]:visible').click();
        await waitForStep(page, 1);
        await fixture.reload(h);
        await page.evaluate(() => window.LearnEngine.start('more-chats-v1', 'smoke'));
        await waitForStep(page, 1);
        await page.locator('.timeline-side [data-back]:visible').waitFor({ timeout: 6000 });
        assert.equal((await readState(page)).state.run, initial.run);
        await page.evaluate(() => window.setConversationView('classic'));
        await waitForStep(page, 0);
        assert.equal((await readState(page)).state.run, initial.run);
        assert.match((await readState(page)).bubble, /New conversation/);
        assert.equal(await page.locator('mc-agent-timeline:visible').count(), 0);
        assert.deepEqual(fixture.errors(h), []);
        fixture.ok('Classic default, changed view, same saved run, reload, switched back');
      } finally { await h.ctx.close(); }
    });
    for (const mode of ['classic', 'timeline']) {
      section(`matrix-chrome-${mode}-${width}`, `Browser and finished chat controls, ${mode}, ${width}`, async () => {
        const h = await fixture.open(width, { mc_conversation_view: mode });
        try {
          const { page } = h;
          await page.evaluate(() => window.LearnEngine.start('floor-v1', 'smoke'));
          await page.locator('.fl-fig[data-fl-session="learn-pip"] .fl-cta:visible').click();
          const win = page.locator('[data-modal-id="learn_practice"].focused');
          await win.locator('.project-browser-btn:visible').waitFor({ timeout: 6000 });
          assert.equal(await win.locator('.project-browser-btn').getAttribute('aria-label'), 'Open the browser pane');
          const host = mode === 'timeline' ? 'mc-agent-timeline .timeline-main' : '#agent-output-learn-pip';
          await win.locator(host + ':visible').waitFor({ timeout: 6000 });
          if (mode === 'classic' && width === 412) await win.locator('.mch-expand:visible').click();
          assert.equal(await win.locator('.btn-stop:visible').count(), 0);
          assert.equal(await win.locator('.btn-interrupt-send:visible').count(), 0);
          assert.deepEqual(fixture.errors(h), []);
          fixture.ok('Browser in title bar and finished chat offers no Stop or Interrupt');
        } finally { await h.ctx.close(); }
      });
    }
  }
  for (const mode of ['classic', 'timeline']) section(`matrix-legacy-${mode}`, `Resume a Classic-era saved chat in ${mode}`, async () => {
    const id = 'more-chats-v1';
    const runId = 'run-classic-fixture';
    const at = '2026-12-22T20:00:00Z';
    const h = await fixture.open(412, {
      mc_conversation_view: mode,
      'learn.progress': JSON.stringify({ v: 1, lessons: { [id]: {
        version: 1, fixture: 1, runId, status: 'paused', step: mode === 'timeline' ? 1 : 0,
        verified: mode === 'timeline' ? [{ run: runId, step: 'second', id: runId + ':second', at: Date.parse(at) }] : [],
      } } }),
      'learn.practice.mainAgent': JSON.stringify({ runId, armed: true, defaultCharacter: '', description: null,
        sessions: [
          { sid: 'learn-main-1', csid: 'learn-main-1-transcript', ref: 'project:helper', seeded: true,
            picked: true, startedAt: at, lastAt: at, messages: ['What is in this project?'], run_id: runId },
          { sid: 'learn-main-2', csid: 'learn-main-2-transcript', ref: 'project:planner',
            picked: true, startedAt: at, lastAt: at, messages: ['Plan my next step.'], run_id: runId },
        ],
      }),
    });
    try {
      await h.page.evaluate(id => window.LearnEngine.start(id, 'smoke'), id);
      await waitForStep(h.page, 0);
      assert.equal((await readState(h.page)).state.run, runId);
      if (mode === 'timeline') await h.page.locator('.timeline-main [data-new]:visible').waitFor({ timeout: 6000 });
      const before = await h.page.evaluate(() => LearnPractice.mainAgent.sessions());
      assert.deepEqual(before.map(chat => chat.sid), ['learn-main-1', 'learn-main-2']);
      await play(h, 'more-chats', 3, mode, 412, false);
      assert.deepEqual(fixture.errors(h), []);
      fixture.ok('Legacy chat is preserved and the lesson can finish');
    } finally { await h.ctx.close(); }
  });
}
