#!/usr/bin/env node
/**
 * Chat and project emoji pickers — headless behaviour test.
 *
 * The picker (composer-extras.js) is a popover beside the agent-chat input:
 *   * a cell must insert AT THE CARET (not append), replacing any selection,
 *     and leave the textarea focused — a click that steals focus loses the caret
 *     and the second pick lands at the end;
 *   * it stays open for several picks, closes on an outside click, on Esc, and
 *     on a second press of its own button;
 *   * Recent appears after a pick, keeps one deduped row newest first, and
 *     survives reopening the picker and reloading the page;
 *   * at <=960px the button sits inside the composer pill, left (mobile-composer-room.mjs
 *     also covers the phone picker's placement).
 * Both pickers scroll within their original height at 1440 and 390px.
 *
 * Hermetic, same harness shape as slash-autocomplete.mjs.
 * RUN:  cd tools/smoke && node chat-emoji-picker.mjs
 * Set SHOT_DIR to save screenshots. Set EMOJI_TEST_DATA to a local copy of
 * https://www.unicode.org/Public/emoji/13.0/emoji-test.txt to check its versioned
 * repertoire. The fixture is read locally so the smoke stays offline.
 */
import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { CHAT_EMOJI_GROUPS, PROJECT_EMOJI_GROUPS } from '../../static/js/emoji-sets.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const ORIGIN = 'http://mc.smoke.test';
const PID = 'smoke_alpha';
const PHONE_CHATS = ['emoji-one', 'emoji-two'].map(id => ({
  mc_session_id: id, claude_session_id: `csid-${id}`, provider: 'claude',
  label: id, first_user: id, last_user: id, turns: 1, status: 'completed', mtime: 1000,
}));

const read = (...p) => readFileSync(resolve(REPO_ROOT, ...p), 'utf8');
const INDEX_HTML = read('static', 'index.html');
const PROJECTS_JSON = read('tools', 'smoke', 'fixtures', 'projects.json');
const SHOT_DIR = process.env.SHOT_DIR;
if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });

function router(route) {
  const path = new URL(route.request().url()).pathname;
  const json = (body) => route.fulfill({ status: 200, contentType: 'application/json', body });
  if (path === '/' || path === '/index.html')
    return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
  if (path.startsWith('/static/js/')) {
    try {
      return route.fulfill({ status: 200, contentType: 'text/javascript; charset=utf-8',
        body: read('static', 'js', path.split('/').pop()) });
    } catch { return route.abort(); }
  }
  if (path.startsWith('/static/css/')) {
    try {
      return route.fulfill({ status: 200, contentType: 'text/css; charset=utf-8',
        body: read('static', 'css', path.split('/').pop()) });
    } catch { return route.abort(); }
  }
  if (path === '/api/config') return json('{"walkthrough_done":true,"setup_completed":true}');
  if (path === '/api/characters' || path.endsWith('/agent/log')) return json('[]');
  if (path.endsWith('/agent/status')) return json('{"sessions":[]}');
  if (path.endsWith('/conversations')) return json(JSON.stringify(PHONE_CHATS));
  if (path === '/api/projects') {
    const patched = JSON.parse(PROJECTS_JSON);
    if (patched[0]) patched[0].project_path = '/smoke/alpha';
    return json(JSON.stringify(patched));
  }
  return route.abort();
}

const failures = [];
function check(name, cond, detail) {
  if (cond) console.log(`✅ ${name}`);
  else { console.error(`❌ ${name}${detail ? ` — ${detail}` : ''}`); failures.push(name); }
}

const unicodeDataPath = process.env.EMOJI_TEST_DATA;
let emoji13;
if (unicodeDataPath) {
  const data = readFileSync(unicodeDataPath, 'utf8');
  if (!/^# Version: 13\.0\s*$/m.test(data)) throw new Error('Expected Emoji 13.0 test data');
  const entries = data.split(/^# group: Flags\s*$/m)[0].matchAll(/^([0-9A-F ]+)\s*; fully-qualified/gm);
  emoji13 = new Set(Array.from(entries, ([, hex]) =>
    String.fromCodePoint(...hex.trim().split(' ').map(cp => Number.parseInt(cp, 16)))));
} else {
  console.log('Unicode repertoire check skipped (EMOJI_TEST_DATA is unset).');
}

const catalogs = [
  ['chat', CHAT_EMOJI_GROUPS, 8, 250, 300],
  ['project', PROJECT_EMOJI_GROUPS, 10, 120, 150],
];
for (const [name, groups, groupCount, min, max] of catalogs) {
  const icons = groups.flatMap(([, list]) => list);
  const distinct = new Set(icons.map(icon => icon.replaceAll('\uFE0F', '')));
  const flags = icons.filter(icon => /[\p{Regional_Indicator}🏁🚩🎌🏳🏴]/u.test(icon));
  check(`${name}: ${icons.length} entries in ${groups.length} groups`,
    icons.length >= min && icons.length <= max && groups.length === groupCount);
  check(`${name}: no duplicate emoji`, distinct.size === icons.length);
  check(`${name}: no flags`, flags.length === 0, flags.join(' '));
  if (emoji13) {
    const invalid = icons.filter(icon => !emoji13.has(icon));
    check(`${name}: all entries are fully-qualified Emoji 13.0 or older`, invalid.length === 0, invalid.join(' '));
  }
}

const browser = await chromium.launch();
const pageErrors = [];

async function openComposer(viewport) {
  const ctx = await browser.newContext({ viewport, hasTouch: viewport.width === 390 });
  const page = await ctx.newPage();
  if (viewport.width === 390) {
    await page.addInitScript(() => {
      // Model a web keyboard that resizes only the visual viewport.
      const vv = Object.assign(new EventTarget(), {
        height: innerHeight, width: innerWidth, offsetTop: 0, offsetLeft: 0, scale: 1,
      });
      Object.defineProperty(window, 'visualViewport', { value: vv });
    });
  }
  await page.route('**/*', router);
  page.on('pageerror', (e) => {
    const m = e.message || String(e);
    if (/dynamically imported module/.test(m) && /cdn\./.test(m)) return;
    pageErrors.push(m);
  });
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await showComposer(page);
  return page;
}

async function showComposer(page) {
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row', { timeout: 15000 });
  await page.evaluate(async (pid) => {
    openProjectModal(pid);
    window.agentConvNew = window.agentConvNew || {};
    agentConvNew[pid] = true;
    if (typeof refreshModal === 'function') refreshModal();
    await new Promise(r => setTimeout(r, 600));
  }, PID);
  await page.waitForSelector(`#agent-task-${PID}`, { timeout: 10000 });
}

async function checkPickerLayout(page, label, picker, scroller, maxHeight) {
  const { width, height } = page.viewportSize();
  const box = await page.locator(picker).boundingBox();
  check(`${label} at ${width}px: fully on screen and at most ${maxHeight}px tall`,
    box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width
      && box.y + box.height <= height && box.height <= maxHeight,
    JSON.stringify(box));
  const overflow = await page.locator(scroller).evaluate(el => ({
    vertical: el.scrollHeight > el.clientHeight && getComputedStyle(el).overflowY === 'auto',
    horizontal: el.scrollWidth > el.clientWidth,
  }));
  check(`${label} at ${width}px: scrolls vertically inside the picker`,
    overflow.vertical && !overflow.horizontal, JSON.stringify(overflow));
  if (SHOT_DIR) {
    await page.screenshot({
      path: resolve(SHOT_DIR, `${label}-${width}.png`),
      animations: 'disabled',
    });
  }
}

async function checkProjectPicker(page) {
  const writes = [];
  await page.route(`**/api/project/${PID}`, route => {
    writes.push(route.request().postDataJSON().emoji);
    return route.fulfill({ json: { ok: true } });
  });
  await page.evaluate(pid => openProjectProfileDialog(pid), PID);
  const emojiButton = page.locator('#profile-dialog-box button[onclick^="editProjectEmoji("]');
  await emojiButton.click();
  await page.waitForSelector('#emoji-picker-overlay.visible');
  check('project: renders all categories and icons',
    await page.locator('.epk-label').count() === PROJECT_EMOJI_GROUPS.length
      && await page.locator('.epk-cell').count() === PROJECT_EMOJI_GROUPS.flatMap(([, list]) => list).length);
  await checkPickerLayout(page, 'project', '.emoji-picker', '#epk-grid', 422);

  const last = page.locator('.epk-cell').last();
  const emoji = await last.textContent();
  const save = page.waitForResponse(`**/api/project/${PID}`);
  await last.click();
  await save;
  check('project: a scrolled-to icon saves and closes the picker',
    writes[0] === emoji && await page.locator('#emoji-picker-overlay.visible').count() === 0);

  await emojiButton.click();
  check('project: reopens at the first category',
    await page.locator('#epk-grid').evaluate(el => el.scrollTop === 0));
  const remove = page.waitForResponse(`**/api/project/${PID}`);
  await page.locator('#epk-clear-btn').click();
  await remove;
  check('project: Remove clears the icon and closes the picker',
    writes[1] === '' && await page.locator('#emoji-picker-overlay.visible').count() === 0);
}

// ── Desktop ────────────────────────────────────────────────────────────────
{
  const page = await openComposer({ width: 1440, height: 900 });
  const ta = `#agent-task-${PID}`;
  const btn = `#btn-emoji-agent-task-${PID}`;
  const pop = '.chat-emoji-pop';
  const palette = page.locator(`${pop} > .cep-grid .cep-cell`);
  const recent = page.locator('.cep-recent');
  const recentCells = recent.locator('.cep-cell');
  const recentOrder = async () => (await recentCells.allTextContents()).join(' ');
  const val = () => page.inputValue(ta);
  const focused = () => page.evaluate((s) => document.activeElement === document.querySelector(s), ta);

  check('desktop: emoji button is visible', await page.locator(btn).isVisible());
  check('tooltip names the OS picker', /Win\s*\+\s*\./.test(await page.getAttribute(btn, 'title') || ''));

  await page.click(ta);
  await page.type(ta, 'ab');
  await page.evaluate((s) => document.querySelector(s).setSelectionRange(1, 1), ta);
  await page.click(btn);
  check('click opens the picker', await page.locator(pop).count() === 1);
  check('chat: renders all categories and emoji',
    await page.locator(`${pop} > .cep-label`).count() === CHAT_EMOJI_GROUPS.length
      && await palette.count() === CHAT_EMOJI_GROUPS.flatMap(([, list]) => list).length);
  const gestures = page.locator('.cep-label', { hasText: /^People & gestures$/ })
    .locator('xpath=following-sibling::*[1]');
  check('chat: People & gestures contains face palm and shrug',
    await gestures.locator('[data-emoji="🤦"]').count() === 1
      && await gestures.locator('[data-emoji="🤷"]').count() === 1);
  check('Recent is hidden in a fresh browser context', !await recent.isVisible());

  const first = await palette.first().getAttribute('data-emoji');
  await palette.first().click();
  check('inserts at the caret, not at the end', (await val()) === `a${first}b`, JSON.stringify(await val()));
  check('textarea keeps focus after a pick', await focused());
  check('picker stays open for another pick', await page.locator(pop).count() === 1);

  const second = await palette.nth(1).getAttribute('data-emoji');
  await palette.nth(1).click();
  check('second pick lands after the first (caret advanced)',
    (await val()) === `a${first}${second}b`, JSON.stringify(await val()));
  check('Recent updates newest first while the picker is open',
    await recent.isVisible() && await recentOrder() === `${second} ${first}`);

  // A selection is replaced.
  await page.evaluate((s) => document.querySelector(s).setSelectionRange(0, 1), ta);
  const third = await palette.nth(2).getAttribute('data-emoji');
  await palette.nth(2).click();
  check('a selection is replaced by the pick', (await val()).startsWith(third), JSON.stringify(await val()));

  await page.mouse.click(5, 400);
  await page.waitForTimeout(100);
  check('outside click closes', await page.locator(pop).count() === 0);

  await page.click(ta);
  await page.click(btn);
  check('Recent survives closing and reopening the picker',
    await recentOrder() === `${third} ${second} ${first}`);
  const beforeRecentPick = await val();
  await page.evaluate(s => {
    const field = document.querySelector(s);
    field.setSelectionRange(field.value.length, field.value.length);
  }, ta);
  await recentCells.last().click();
  check('picking from Recent inserts the emoji and moves it first without duplicates',
    await val() === beforeRecentPick + first && await recentOrder() === `${first} ${third} ${second}`);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(100);
  check('Esc closes', await page.locator(pop).count() === 0);
  check('Esc returns focus to the textarea', await focused());

  await page.click(btn);
  await page.click(btn);
  check('second press of the button closes', await page.locator(pop).count() === 0);

  await page.click(btn);
  for (let i = 3; i < 9; i++) await palette.nth(i).click();
  const expected = (await palette.allTextContents()).slice(3, 9).reverse().concat(first, third).join(' ');
  check('Recent keeps exactly the eight newest distinct picks', await recentOrder() === expected);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await showComposer(page);
  await page.click(btn);
  check('Recent survives a page reload', await recent.isVisible() && await recentOrder() === expected);
  await checkPickerLayout(page, 'chat', pop, pop, 280);
  await page.click(btn);

  await checkProjectPicker(page);
  check('no uncaught exceptions (desktop)', pageErrors.length === 0, pageErrors.join(' | '));
  await page.context().close();
}

// ── Mobile (<=960px): the button moves INSIDE the composer pill, left ──────
{
  const page = await openComposer({ width: 390, height: 900 });
  const ta = `#agent-task-${PID}`;
  const btn = `#btn-emoji-agent-task-${PID}`;
  const m = await page.evaluate((sel) => {
    const b = document.querySelector(sel);
    if (!b) return { found: false };
    const f = b.closest('.composer-field');
    const r = b.getBoundingClientRect();
    return { found: true, inField: !!f, first: !!f && f.firstElementChild === b,
      shown: getComputedStyle(b).display !== 'none' && r.width > 0 };
  }, btn);
  check('mobile: one emoji button, visible, first inside the composer pill (left)',
    m.found && m.inField && m.first && m.shown, JSON.stringify(m));
  check('mobile: no second emoji button outside the pill',
    await page.locator('.btn-emoji').count() === 1);
  const pop = page.locator('.chat-emoji-pop');
  const pickerGap = () => page.locator(ta).evaluate(el => {
    const pill = el.closest('.composer-field').getBoundingClientRect();
    const tray = document.querySelector('.chat-emoji-pop').getBoundingClientRect();
    return { gap: pill.top - tray.bottom, pillTop: pill.top, trayTop: tray.top };
  });
  const nextFrame = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
  const setKeyboard = async shown => {
    await page.evaluate(shown => {
      visualViewport.height = innerHeight - (shown ? 350 : 0);
      visualViewport.dispatchEvent(new Event('resize'));
    }, shown);
    await page.waitForFunction(shown => {
      const height = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--mc-app-vh'));
      return shown ? height < innerHeight - 300 : height === innerHeight;
    }, shown);
  };
  await page.tap(btn);
  const fullSize = await pickerGap();
  check('mobile: opening with an unfocused field puts the tray directly above the pill',
    fullSize.gap >= 4 && fullSize.gap <= 9 && await page.locator(ta).evaluate(el => el !== document.activeElement),
    JSON.stringify(fullSize));
  await page.locator(ta).focus();
  await setKeyboard(true);
  const keyboardUp = await pickerGap();
  check('mobile: tray follows the pill when the visual viewport shrinks',
    fullSize.pillTop - keyboardUp.pillTop > 300 && keyboardUp.gap >= 4 && keyboardUp.gap <= 9 && keyboardUp.trayTop >= 0,
    JSON.stringify(keyboardUp));
  await page.tap(btn);
  await page.tap(btn);
  const openedWithKeyboard = await pickerGap();
  check('mobile: opening with the keyboard already up places the tray above the pill',
    Math.abs(openedWithKeyboard.pillTop - keyboardUp.pillTop) < 1 &&
      Math.abs(openedWithKeyboard.gap - keyboardUp.gap) < 1, JSON.stringify(openedWithKeyboard));
  await setKeyboard(false);
  const keyboardDown = await pickerGap();
  check('mobile: tray follows the pill when the visual viewport grows',
    keyboardDown.pillTop - keyboardUp.pillTop > 300 && keyboardDown.gap >= 4 && keyboardDown.gap <= 9,
    JSON.stringify(keyboardDown));
  // Reflow after the old viewport-driven positioning timers have expired.
  await page.waitForTimeout(800);
  const composer = page.locator('.agent-input-row').filter({ has: page.locator(ta) });
  await composer.evaluate(el => { el.style.transform = 'translateY(-24px)'; });
  await nextFrame();
  const moved = await pickerGap();
  check('mobile: later composer movement keeps the same gap without another viewport resize',
    Math.abs(keyboardDown.pillTop - moved.pillTop - 24) < 1 && Math.abs(keyboardDown.gap - moved.gap) < 1,
    JSON.stringify(moved));
  await composer.evaluate(el => { el.style.transform = ''; });
  const last = page.locator('.cep-cell').last();
  const emoji = await last.getAttribute('data-emoji');
  await last.tap();
  check('mobile: a scrolled-to emoji inserts and the picker stays open',
    await page.inputValue(ta) === emoji && await page.locator('.chat-emoji-pop').count() === 1);
  await page.locator('.chat-emoji-pop > .cep-grid [data-emoji="🤷"]').tap();
  await page.locator('.chat-emoji-pop > .cep-grid [data-emoji="🤦"]').tap();
  check('mobile: three picks in one opening all land in the field',
    await page.inputValue(ta) === `${emoji}🤷🤦`, JSON.stringify(await page.inputValue(ta)));
  await page.tap(btn);
  check('mobile: the emoji button closes the open picker',
    await page.locator('.chat-emoji-pop').count() === 0);
  await page.tap(btn);
  check('mobile: Recent shows the latest picks first after reopening',
    (await page.locator('.cep-recent .cep-cell').allTextContents()).join(' ') === `🤦 🤷 ${emoji}`);
  await checkPickerLayout(page, 'chat', '.chat-emoji-pop', '.chat-emoji-pop', 280);
  await page.locator(ta).dispatchEvent('pointerdown', { pointerType: 'touch', bubbles: true });
  check('mobile: outside touch pointerdown dismisses before any compatibility mouse event', await pop.count() === 0);

  const [firstSid, secondSid] = PHONE_CHATS.map(chat => chat.mc_session_id);
  await page.evaluate(({ pid, chats }) => {
    for (const { mc_session_id: sessionId, claude_session_id: claudeSessionId } of chats) {
      agentHistory.unshift({ projectId: pid, sessionId, task: sessionId, status: 'completed' });
      agentStatusCache[sessionId] = { projectId: pid, status: 'completed', task: sessionId,
        claudeSessionId, provider: 'claude' };
      agentOutputBuffers[sessionId] = [sessionId];
    }
    switchAgentTab(pid, chats[0].mc_session_id);
  }, { pid: PID, chats: PHONE_CHATS });
  await page.locator(`#btn-emoji-agent-followup-${firstSid}`).tap();
  await pop.waitFor({ state: 'visible' });
  await page.evaluate(({ pid, sid }) => switchAgentTab(pid, sid), { pid: PID, sid: secondSid });
  const secondButton = page.locator(`#btn-emoji-agent-followup-${secondSid}`);
  await secondButton.waitFor();
  check('mobile: switching chats removes the previous tray', await pop.count() === 0);
  await secondButton.tap();
  await pop.waitFor({ state: 'visible' });
  const channel = page.getByRole('tab', { name: 'Channel', exact: true });
  await page.evaluate(() => history.back());
  await channel.waitFor({ timeout: 5000 });
  check('mobile: Back from chat to the conversation list removes the tray', await pop.count() === 0);
  await channel.tap();
  check('mobile: the tray stays closed when Channel opens', await pop.count() === 0);
  await checkProjectPicker(page);
  check('no uncaught exceptions (mobile)', pageErrors.length === 0, pageErrors.join(' | '));
  await page.context().close();
}

await browser.close();
if (failures.length) {
  console.error(`\n❌ FAIL — ${failures.length} behaviour(s) broken: ${failures.join(', ')}`);
  process.exit(1);
}
console.log('\n✅ PASS — chat and project emoji pickers behave correctly.');
