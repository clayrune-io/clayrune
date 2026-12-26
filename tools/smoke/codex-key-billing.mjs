#!/usr/bin/env node
/**
 * Codex on an OpenAI API key: the chat badge, the Usage block and the settings
 * card (static/js/codex-key-billing.js, docs/CODEX_KEY_BILLING_SPEC.md section 9).
 *
 * Pins, at 1440 px and 390 px:
 *   1. off / on / near the cap / cap reached / halted / unreadable each say what
 *      is happening in words, with the spend bar in the matching colour.
 *   2. The passcode prompt opens for turning on, raising the cap, allowing more
 *      runs, changing the vault entry and Try again. Lowering or turning off
 *      sends at once, with no prompt.
 *   3. A refused passcode and a cancelled prompt change nothing and say so.
 *   4. The badge with the cost is on screen in a chat on the key, also with the
 *      phone's folded header; never in a chat that has not used the key.
 *   5. Start a new count is there exactly when the server says can_restart_count,
 *      warns before the passcode, and shows the server's answer (200/403/409/500).
 *   6. No key value is on the page, and nothing runs off the side.
 *
 * Hermetic: page and assets from THIS checkout, every /api answer canned.
 * RUN: node tools/smoke/codex-key-billing.mjs   (screenshots: _scratch/codex_key_billing)
 */
import { readFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const STATIC = loadStaticJsCss(ROOT);
const HTML = readFileSync(resolve(ROOT, 'static/index.html'), 'utf8');
const SHOTS = resolve(ROOT, '_scratch/codex_key_billing');
mkdirSync(SHOTS, { recursive: true });

const PASSCODE = 'open-sesame';
const PID = 'codex_key_smoke';
const project = { id: PID, name: 'Codex key preview', status: 'active', domain: 'general', description: '',
  summary: '', current_task: 'Idle', next_action: '', activity_log: [], backlog: [], project_path: '/smoke',
  provider: 'codex', use_streaming_agent: true, display_order: 0 };

let checks = 0; let bad = 0;
const check = (cond, label, detail = '') => {
  checks++;
  if (cond) console.log('PASS ' + label); else { bad++; console.error(`FAIL ${label} ${detail}`); }
};

const at = (hours) => new Date(Date.now() + hours * 3600e3).toISOString();
const row = (over) => ({ input: 1, cached: 0.1, write: 1.25, output: 5, reserve_usd: over / 3, overshoot_per_run_usd: over });

/** The shape of mc/codex_key_budget.status(). */
function makeStatus(kind) {
  const settings = kind === 'badsettings' ? null : { enabled: !kind.startsWith('off'), cap_usd: 25, secret_name: kind.startsWith('off') ? '' : 'openai-work', max_runs: 2, prices: {} };
  const spent = { near: 21.4, cap: 25.6, on: 3.1, halted: 3.1 }[kind];
  const live = kind === 'on' ? 0.42 : 0;
  const reason = { halted: 'OpenAI rejected the API key', cap: 'the cap for this window is spent',
    unreadable: 'the Codex API key spend record could not be read', missing: 'the Codex API key spend record is missing',
    badsettings: 'the Codex API key settings file could not be read' }[kind] || '';
  return {
    cost_basis: "Clayrune's own count (tokens x price), not OpenAI's bill", tier: 'standard', applies: true,
    price_source: 'https://example.test/pricing', prices_read_on: '2026-12-25', context_window: 272000,
    state: { off: 'off', on: 'ready', near: 'ready', cap: 'cap_reached', halted: 'halted', unreadable: 'unreadable',
      missing: 'unreadable', offmissing: 'off', badsettings: 'unreadable' }[kind],
    can_restart_count: ['unreadable', 'missing', 'offmissing'].includes(kind),
    reason, settings,
    window: spent === undefined ? null : { opened_at: at(-48), resets_at: at(70), ended: false, spent_usd: spent, live_usd: live,
      held_usd: live ? 0.84 : 0, left_usd: Math.max(0, 25 - spent - live), runs: 7 },
    running: live ? [{ run_id: 'r9', session_id: 'key-chat', model: 'gpt-6.2-sol', live_usd: live, started_at: at(-0.1) }] : [],
    recent: spent === undefined ? [] : [
      { run_id: 'r8', session_id: 'key-chat', kind: 'turn', model: 'gpt-6.2-sol', usd: 1.27, how: 'metered', started_at: at(-3), settled_at: at(-2.9) },
      { run_id: 'r7', session_id: 'x', kind: 'oneshot', model: 'gpt-6-luna', usd: 0.004, how: 'reserve', started_at: at(-5), settled_at: at(-4.9) }],
    halt: kind === 'halted' ? { kind: 'key_rejected', reason, at: at(-1) } : null,
    models: { 'gpt-6.2-sol': row(2.64), 'gpt-6-luna': row(0.132), 'gpt-6.3-astra': row(10.56) },
    worst_case_overshoot_usd: {},
  };
}

const browser = await chromium.launch();

async function open(width, kind) {
  const context = await browser.newContext({ viewport: { width, height: width < 500 ? 844 : 1000 } });
  const page = await context.newPage();
  const srv = { status: makeStatus(kind), writes: [], passcodes: 0, errors: [], chatCost: 1.69, chatRunning: true, restart: 'ok', kept: '' };
  page.on('pageerror', (e) => srv.errors.push(e.message));
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); });
  await page.route('**/*', (route) => {
    const req = route.request(); const url = new URL(req.url()); const path = url.pathname;
    const json = (data, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });
    if (req.url().includes('/mermaid@')) return route.fulfill({ contentType: 'text/javascript', body: 'export default { initialize() {}, run: async () => {} };' });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: HTML });
    if (STATIC[path]) return route.fulfill({ contentType: STATIC[path][0], body: STATIC[path][1] });
    if (path === '/api/projects') return json([project]);
    if (path === '/api/config') return json({ default_provider: 'codex' });
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (path === '/api/characters') return json([]);
    if (path === '/api/secrets') return json({ locked: false, secrets: [
      { name: 'openai-work', scope: 'global', kind: 'password', allow_unattended: true, readable: true },
      { name: 'openai-spare', scope: 'global', kind: 'password', allow_unattended: false, readable: true },
      { name: 'other-project-key', scope: 'elsewhere', kind: 'password', allow_unattended: true, readable: true },
      { name: 'some-2fa', scope: 'global', kind: 'totp', allow_unattended: true, readable: true }] });
    if (path === '/api/agent/providers') return json({ default: 'codex', providers: [
      { name: 'codex', display_name: 'Codex CLI', installed: true, version: '1.0.0', auth_status: 'ok', capabilities: {}, default: true, in_use: true }] });
    if (path === '/api/codex-key/status') {
      const sid = url.searchParams.get('session_id');
      return json(sid ? { ...srv.status, session: { session_id: sid, cost_usd: sid === 'key-chat' || srv.chatCost === null ? srv.chatCost : 0,
        running: sid === 'key-chat' && srv.chatRunning } } : srv.status);
    }
    if (path === '/api/codex-key/restart-count') {
      const body = JSON.parse(req.postData() || '{}');
      if (srv.restart === 'unattended') return json({ error: 'this action needs a human; an unattended agent session cannot change how Codex runs are paid for' }, 403);
      srv.passcodes++;
      if (body.passcode !== PASSCODE) return json({ error: 'bad_passcode', message: 'wrong passcode' }, 403);
      if (srv.restart === '409') { srv.status = makeStatus('on'); return json({ error: 'the spend record is in order, so there is nothing to repair' }, 409); }
      if (srv.restart === '500') return json({ error: 'the spend record could not be opened or replaced, so nothing was changed: PermissionError' }, 500);
      srv.writes.push({ path, change: {}, withPasscode: true });
      Object.assign(srv.status, { can_restart_count: false, reason: '', state: srv.status.settings.enabled ? 'ready' : 'off' });
      return json({ ...srv.status, kept_file: srv.kept, message: 'The count starts again at $0.00. What Codex already spent on the OpenAI API key this week is no longer counted, '
        + 'so up to $25.00 more can be spent before the weekly allowance is back.' + (srv.kept ? ` The damaged record was kept as ${srv.kept}.` : '') });
    }
    if (path === '/api/codex-key/settings' || path === '/api/codex-key/retry') {
      const body = JSON.parse(req.postData() || '{}');
      const was = srv.status.settings; const retry = path.endsWith('retry');
      const needs = retry || (body.enabled && !was.enabled) || body.cap_usd > was.cap_usd || body.max_runs > was.max_runs
        || (body.secret_name !== undefined && body.secret_name !== was.secret_name);
      if (needs || body.passcode) {
        srv.passcodes++;
        if (body.passcode !== PASSCODE) return json({ error: 'bad_passcode', message: 'wrong passcode' }, 403);
      }
      const { passcode, ...change } = body;
      srv.writes.push({ path, change, withPasscode: !!passcode });
      Object.assign(was, change);
      if (retry) { srv.status.halt = null; srv.status.reason = ''; }
      srv.status.state = !was.enabled ? 'off' : srv.status.halt ? 'halted' : 'ready';
      return json(srv.status);
    }
    return route.abort();
  });
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  return { page, srv, context };
}

async function openCard(page) {
  await page.evaluate(() => window.openSettings());
  await page.waitForSelector('#settings-providers-section', { state: 'attached' });
  await page.evaluate(() => {
    window.drillSettings('providers');
    const pane = document.querySelector('#settings-detail .settings-detail-pane[data-cat="providers"]');
    window.drillSettingsSub([...pane.children].filter((e) => e.classList.contains('settings-section'))
      .findIndex((s) => s.id === 'settings-providers-section'));
  });
  const toggle = page.locator('#prov-card-toggle-codex[aria-expanded="false"]');
  if (await toggle.count()) await toggle.click();
  await page.waitForSelector('#ckb-enabled');
}

const text = (page, sel) => page.locator(sel).innerText();
const prompt = (page) => page.locator('[id^="hp-passcode-"]');
const settle = (page) => page.waitForFunction(() => { const m = document.getElementById('ckb-msg'); return m && m.textContent && m.dataset.kind !== 'pending'; });
/** The answer line is really in view, not below the fold or behind something. */
const answerInView = (page) => page.waitForFunction(() => {
  const m = document.getElementById('ckb-msg'); const r = m.getBoundingClientRect();
  return r.height > 0 && [r.top + 3, r.bottom - 3].every((y) => m.contains(document.elementFromPoint(r.left + 8, y)));
}, null, { timeout: 3000 }).then(() => true, () => false);
async function confirm(page, code) {
  await prompt(page).waitFor();
  await prompt(page).fill(code);
  await page.locator('[id^="hp-body-"] .btn-add').click();
}
async function shootCard(page, name) {
  // A tall window for the picture only, so the whole card is in it.
  const size = page.viewportSize();
  await page.setViewportSize({ width: size.width, height: 2200 });
  const card = page.locator('#codex-key-card');
  await card.scrollIntoViewIfNeeded();
  await card.screenshot({ path: resolve(SHOTS, name + '.png') });
  await page.setViewportSize(size);
}
/** Controls and text of `sel` that stick out past the window's sides. */
const outside = (page, sel) => page.evaluate((s) => [...document.querySelectorAll(`${s}, ${s} *`)].filter((e) => {
  const r = e.getBoundingClientRect(); return r.width && (r.left < -0.5 || r.right > innerWidth + 0.5);
}).map((e) => e.id || e.className || e.tagName), sel);

async function settings(width) {
  const w = width + ': ';
  // ── off, then the whole way to on ──
  {
    const { page, srv, context } = await open(width, 'off');
    await openCard(page);
    check((await text(page, '#ckb-state')).startsWith('Off.'), w + 'off says Off');
    check(await page.locator('#codex-key-card .ckb-bar').count() === 0, w + 'off with no spend shows no bar');
    const opts = await page.locator('#ckb-secret option').allTextContents();
    check(opts.includes('openai-work') && opts.some((o) => o.startsWith('openai-spare (only')), w + 'vault entries are listed by name', opts.join('|'));
    check(!opts.some((o) => /other-project|2fa/.test(o)), w + 'entries that cannot be used are left out', opts.join('|'));
    const card = await text(page, '#codex-key-card');
    check(/standard speed/.test(card) && /Sub-agents, web search, image generation and ChatGPT connectors are off/.test(card), w + 'says what is off on the key');
    check(/Clayrune's own count/.test(card) && /not OpenAI's bill/.test(card), w + 'says whose count the dollars are');
    check(/Worst case: \$21\.12 over, with 2 runs on gpt-6\.3-astra/.test(card), w + 'worst case for the dearest model');
    await shootCard(page, `settings-off-${width}`);

    await page.locator('#ckb-enabled').click(); await settle(page);
    check(/Choose the vault entry/.test(await text(page, '#ckb-msg')) && !(await page.isChecked('#ckb-enabled')), w + 'on without a vault entry is refused in words');
    check(srv.passcodes === 0 && srv.writes.length === 0, w + 'and sends nothing');

    await page.selectOption('#ckb-secret', 'openai-work');
    check(/asks for your passcode, to change the vault entry/.test(await text(page, '#ckb-save-hint')), w + 'Save says why it will ask');
    await page.locator('#ckb-enabled').click();
    await prompt(page).waitFor();
    await page.screenshot({ path: resolve(SHOTS, `passcode-prompt-${width}.png`) });
    await confirm(page, 'wrong');
    await page.waitForFunction(() => { const b = document.querySelector('[id^="hp-body-"]'); return b && !b.hasAttribute('aria-busy') && /passcode/i.test(b.innerText) && b.children.length > 3; });
    await page.screenshot({ path: resolve(SHOTS, `passcode-refused-${width}.png`) });
    check(srv.passcodes === 1 && srv.writes.length === 0 && !srv.status.settings.enabled, w + 'a wrong passcode saves nothing');
    await page.locator('[id^="hp-body-"] .btn-secondary').click(); await settle(page);
    check(/Cancelled\. Nothing was changed\./.test(await text(page, '#ckb-msg')) && !(await page.isChecked('#ckb-enabled')), w + 'cancel leaves the switch off and says so');
    check(await page.inputValue('#ckb-secret') === 'openai-work', w + 'the picked entry is kept for another try');
    await page.locator('#ckb-enabled').click(); await confirm(page, PASSCODE); await settle(page);
    const sent = srv.writes.at(-1);
    check(sent.change.enabled === true && sent.change.secret_name === 'openai-work' && srv.writes.length === 1, w + 'one passcode covers entry and switch', JSON.stringify(srv.writes));
    check(await page.isChecked('#ckb-enabled') && (await text(page, '#ckb-state')).startsWith('On.'), w + 'the card now says On');
    check(srv.errors.length === 0, w + 'no page errors (off)', srv.errors.join('; '));
    await context.close();
  }
  // ── on: which changes ask ──
  {
    const { page, srv, context } = await open(width, 'on');
    await openCard(page);
    check(/\$3\.52 of \$25\.00 used/.test(await text(page, '#codex-key-card')), w + 'spend counts finished and running runs');
    check((await outside(page, '#codex-key-card')).length === 0, w + 'nothing runs off the side', (await outside(page, '#codex-key-card')).join(','));
    await page.locator('#ckb-overshoot summary').click();
    await shootCard(page, `settings-on-${width}`);
    await page.fill('#ckb-cap', '');
    check(await page.isDisabled('#ckb-save') && /must be a number/.test(await text(page, '#ckb-save-hint')), w + 'an empty cap cannot be saved');
    await page.fill('#ckb-cap', '10');
    check(/needs no passcode/.test(await text(page, '#ckb-save-hint')), w + 'lowering says no passcode');
    await page.click('#ckb-save'); await settle(page);
    check(srv.writes.length === 1 && !srv.writes[0].withPasscode && srv.status.settings.cap_usd === 10, w + 'lowering the cap saves without a prompt');
    await page.fill('#ckb-cap', '40'); await page.click('#ckb-save'); await confirm(page, PASSCODE); await settle(page);
    check(srv.writes.at(-1).withPasscode && srv.status.settings.cap_usd === 40, w + 'raising the cap asks');
    await page.fill('#ckb-runs', '3');
    check(/with 3 runs/.test(await text(page, '#ckb-overshoot')), w + 'the worst case follows the number of runs');
    await page.click('#ckb-save'); await confirm(page, PASSCODE); await settle(page);
    check(srv.writes.at(-1).withPasscode && srv.status.settings.max_runs === 3, w + 'more runs at once asks');
    const n = srv.passcodes;
    await page.locator('#ckb-enabled').click(); await settle(page);
    check(srv.passcodes === n && srv.writes.at(-1).change.enabled === false && (await text(page, '#ckb-state')).startsWith('Off.'), w + 'turning off is one tap, no prompt');
    check(srv.errors.length === 0, w + 'no page errors (on)', srv.errors.join('; '));
    await context.close();
  }
  // ── near the cap, cap reached, halted, unreadable ──
  for (const [kind, tone, words] of [['near', 'amber', /close to the cap/], ['cap', 'red', /Cap reached\. No new runs/],
    ['halted', 'red', /Stopped: OpenAI rejected the API key\./], ['unreadable', 'red', /could not be read/]]) {
    const { page, srv, context } = await open(width, kind);
    await openCard(page);
    const line = page.locator('#ckb-state');
    check(words.test(await line.innerText()) && await line.getAttribute('data-tone') === tone, `${w}${kind}: ${tone} line in words`, await line.innerText());
    if (kind === 'near' || kind === 'cap') check(await page.locator('#codex-key-card .ckb-spend').getAttribute('data-tone') === tone, `${w}${kind}: bar is ${tone}`);
    if (kind === 'unreadable') check(!/of \$25\.00 used|no runs/i.test(await text(page, '#codex-key-card')), w + 'unreadable: no spend figure is claimed');
    check((await outside(page, '#codex-key-card')).length === 0, `${w}${kind}: nothing runs off the side`);
    await shootCard(page, `settings-${kind}-${width}`);
    if (kind === 'halted') {
      await page.click('#ckb-retry'); await confirm(page, PASSCODE); await settle(page);
      check(srv.writes.at(-1).path.endsWith('/retry') && await page.locator('#ckb-retry').count() === 0
        && (await line.innerText()).startsWith('On.'), w + 'Try again asks, clears the stop, and the button goes');
    }
    check(srv.errors.length === 0, `${w}${kind}: no page errors`, srv.errors.join('; '));
    await context.close();
  }
}

/** Start a new count: when it shows, what it says first, and every answer. */
async function restartCount(width) {
  const w = width + ': restart count, ';
  for (const kind of ['off', 'on', 'halted', 'badsettings']) {
    const { page, srv, context } = await open(width, kind);
    await openCard(page);
    check(await page.locator('#ckb-restart, #ckb-repair').count() === 0, `${w}${kind}: no button when the server says false`);
    check(srv.errors.length === 0, `${w}${kind}: no page errors`, srv.errors.join('; '));
    await context.close();
  }
  const WARNING = /already spent on the key this week stops counting, so up to the full \$25\.00 cap can be spent again/;
  for (const [kind, kept] of [['unreadable', 'codex_key_ledger.damaged-20261225T233000Z-a1b2c3.json'], ['missing', ''], ['offmissing', '']]) {
    const { page, srv, context } = await open(width, kind);
    srv.kept = kept;
    await openCard(page);
    const card = () => text(page, '#codex-key-card');
    check(await page.locator('#ckb-restart').isVisible() && WARNING.test(await text(page, '#ckb-repair')), `${w}${kind}: button and warning are shown`);
    check(!/of \$25\.00 used/.test(await card()), `${w}${kind}: no spend figure is claimed`);
    check((await outside(page, '#codex-key-card')).length === 0, `${w}${kind}: nothing runs off the side`);
    await shootCard(page, `restart-${kind}-${width}`);

    await page.click('#ckb-restart'); await prompt(page).waitFor();
    check(WARNING.test(await text(page, '[id^="hp-body-"]')) && srv.passcodes === 0, `${w}${kind}: the prompt says it too, before anything is sent`);
    if (kind === 'unreadable') await page.screenshot({ path: resolve(SHOTS, `restart-prompt-${width}.png`) });
    await confirm(page, 'wrong');
    await page.waitForFunction(() => /Wrong dashboard passcode/.test(document.querySelector('[id^="hp-body-"]')?.innerText || ''));
    check(srv.writes.length === 0, `${w}${kind}: 403 wrong passcode is said in the prompt, nothing changed`);
    await page.locator('[id^="hp-body-"] .btn-secondary').click(); await settle(page);
    check(/Cancelled\. Nothing was changed\./.test(await text(page, '#ckb-msg')) && await page.locator('#ckb-restart').isEnabled(), `${w}${kind}: cancel keeps the button`);

    const fail = async (mode, words) => {
      srv.restart = mode;
      await page.click('#ckb-restart'); await confirm(page, PASSCODE); await settle(page);
      const said = await text(page, '#ckb-msg');
      check(said.startsWith('No new count was started.') && words.test(said) && await page.getAttribute('#ckb-msg', 'data-kind') === 'bad', `${w}${kind}: ${mode} shows the server's reason`, said);
      check(await answerInView(page), `${w}${kind}: ${mode} answer is in view`);
      if (kind === 'unreadable' && mode === '500') await page.screenshot({ path: resolve(SHOTS, `restart-failed-${width}.png`) });
      check(srv.writes.length === 0 && await page.locator('#ckb-restart').isEnabled(), `${w}${kind}: ${mode} leaves the button for another try`);
    };
    await fail('unattended', /This action needs a human/);
    await fail('500', /could not be opened or replaced, so nothing was changed/);

    srv.restart = 'ok';
    await page.click('#ckb-restart'); await confirm(page, PASSCODE); await settle(page);
    const said = await text(page, '#ckb-msg');
    check(/starts again at \$0\.00/.test(said) && /no longer counted/.test(said) && (!kept || said.includes(kept)), `${w}${kind}: 200 shows the server's message${kept ? ' with the kept file' : ''}`, said);
    check(await answerInView(page), `${w}${kind}: 200 answer is in view`);
    check(await page.locator('#ckb-restart').count() === 0 && srv.writes.length === 1, `${w}${kind}: the button goes`);
    check((await text(page, '#ckb-state')).startsWith(kind === 'offmissing' ? 'Off.' : 'On.'), `${w}${kind}: the state line follows`);
    check((await outside(page, '#codex-key-card')).length === 0, `${w}${kind}: the answer fits the width`);
    if (kind === 'unreadable') await shootCard(page, `restart-done-${width}`);
    check(srv.errors.length === 0, `${w}${kind}: no page errors`, srv.errors.join('; '));
    await context.close();
  }
  // 409: the record is fine after all, so the page was out of date.
  const { page, srv, context } = await open(width, 'unreadable');
  srv.restart = '409';
  await openCard(page);
  await page.click('#ckb-restart'); await confirm(page, PASSCODE); await settle(page);
  await page.waitForFunction(() => !document.getElementById('ckb-restart'));
  check(/No new count was started\. The spend record is in order/.test(await text(page, '#ckb-msg')), w + '409 shows the reason', await text(page, '#ckb-msg'));
  check(/\$3\.52 of \$25\.00 used/.test(await text(page, '#codex-key-card')) && srv.writes.length === 0, w + '409 reloads the card: real spend shown, button gone');
  check(await answerInView(page), w + '409 answer is in view');
  check(srv.errors.length === 0, w + '409: no page errors', srv.errors.join('; '));
  await context.close();
}

async function usage(width) {
  const w = width + ': ';
  for (const kind of ['on', 'off', 'halted', 'unreadable']) {
    const { page, srv, context } = await open(width, kind);
    await page.evaluate(() => window.openUsageReport());
    await page.waitForSelector('#usage-codex-key-surface .ckb-state', { state: 'attached' });
    const box = page.locator('#usage-codex-key-surface');
    const words = await box.innerText();
    if (kind === 'on') {
      check(/\$3\.52 of \$25\.00 used/.test(words) && /7 runs on the key\. Resets /.test(words), w + 'usage: spend, cap, runs and reset', words);
      check(/gpt-6\.2-sol/.test(words) && /\$0\.42 so far/.test(words) && /Clayrune's own count/.test(words), w + 'usage: running run and whose count');
      await box.locator('summary').click();
      check(/under \$0\.01/.test(await box.innerText()) && /Real cost unknown/.test(await box.innerText()), w + 'usage: finished runs, and one with no known cost');
    }
    if (kind === 'off') check(/Off\. When the weekly allowance/.test(words) && await box.locator('.ckb-bar').count() === 0, w + 'usage: off is one line');
    if (kind === 'unreadable') check(/could not be read/.test(words) && !/used|No runs/.test(words), w + 'usage: unreadable claims no figure', words);
    if (kind === 'halted') check(/Stopped: OpenAI rejected/.test(words), w + 'usage: halt reason');
    check((await outside(page, '#usage-codex-key-surface')).length === 0, `${w}usage ${kind}: nothing runs off the side`);
    await box.scrollIntoViewIfNeeded();
    await box.screenshot({ path: resolve(SHOTS, `usage-${kind}-${width}.png`) });
    check(srv.errors.length === 0, `${w}usage ${kind}: no page errors`, srv.errors.join('; '));
    await context.close();
  }
}

/** True when a badge is really on screen: has a box, inside the window, on top. */
const badgeOnScreen = (page) => page.evaluate(() => [...document.querySelectorAll('.codex-key-badge')].filter((b) => {
  const r = b.getBoundingClientRect();
  if (!r.width || r.left < 0 || r.right > innerWidth || r.top < 0 || r.bottom > innerHeight) return false;
  const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return top === b || b.contains(top);
}).map((b) => b.textContent));

/** Opens a chat with the two account-switch lines in it. */
const shower = (page) => (sid, provider) => page.evaluate(([pid, id, prov]) => {
    const now = new Date().toISOString();
    if (!agentHistory.some((s) => s.sessionId === id)) agentHistory.unshift({ projectId: pid, sessionId: id, projectName: 'Codex key preview', task: 'Weekly report', status: 'completed', startedAt: now, provider: prov });
    agentStatusCache[id] = { projectId: pid, status: 'completed', task: 'Weekly report', provider: prov };
    agentOutputBuffers[id] = ['[codex] The Codex weekly allowance is used up until Mon 28 Dec, 09:00. This chat now runs on your OpenAI API key.',
      'The weekly report is complete.', '[codex] The Codex weekly allowance is back. This chat runs on your subscription again.'];
    activeAgentTab[pid] = id; window.openProjectModal(pid); activeAgentTab[pid] = id; window.refreshModal();
  }, [PID, sid, provider]);

/** A cost of null is unknown: never $0.00, and never "used", which is unknown too. */
async function chatUnknownCost(width) {
  const { page, srv, context } = await open(width, 'missing');
  srv.chatCost = null; srv.chatRunning = false;
  await shower(page)('key-chat', 'codex');
  await page.waitForFunction(() => document.querySelector('.codex-key-badge'));
  await page.waitForTimeout(400);
  const seen = await badgeOnScreen(page);
  check(seen.length === 1 && seen[0] === 'OpenAI API key · cost unknown', width + ': an unknown cost says so, never $0.00', JSON.stringify(seen));
  check(srv.errors.length === 0, width + ': unknown cost: no page errors', srv.errors.join('; '));
  await context.close();
}

async function chat(width) {
  const w = width + ': ';
  await chatUnknownCost(width);
  const { page, srv, context } = await open(width, 'on');
  const show = shower(page);
  await show('key-chat', 'codex');
  await page.waitForFunction(() => document.querySelector('.codex-key-badge'));
  await page.waitForTimeout(400);
  let seen = await badgeOnScreen(page);
  check(seen.length === 1 && seen[0] === 'OpenAI API key · $1.69', w + 'one badge on screen, with the cost', JSON.stringify(seen));
  const lines = await page.locator('.agent-line-status').allTextContents();
  check(lines.some((l) => /now runs on your OpenAI API key/.test(l)) && lines.some((l) => /subscription again/.test(l)), w + 'both account-switch lines render as notices', JSON.stringify(lines));
  await page.screenshot({ path: resolve(SHOTS, `chat-${width}.png`) });
  if (width < 500) {
    await page.locator('.mch-expand').click(); await page.waitForTimeout(300);
    seen = await badgeOnScreen(page);
    check(seen.length === 1, w + 'still one badge with the full header open', JSON.stringify(seen));
    await page.screenshot({ path: resolve(SHOTS, `chat-expanded-${width}.png`) });
  }
  srv.chatRunning = false;
  await page.waitForFunction(() => /used/.test(document.querySelector('.codex-key-badge')?.textContent || ''), null, { timeout: 20000 });
  check((await badgeOnScreen(page))[0] === 'OpenAI API key used · $1.69', w + 'after the run it says used');
  await show('plain-chat', 'codex'); await page.waitForTimeout(500);
  check(await page.locator('.codex-key-badge').count() === 0, w + 'no badge in a Codex chat that never used the key');
  await show('claude-chat', 'claude'); await page.waitForTimeout(300);
  check(await page.locator('[data-ckb-chat]').count() === 0, w + 'nothing at all in another vendor\'s chat');
  check(srv.errors.length === 0, w + 'chat: no page errors', srv.errors.join('; '));
  await context.close();
}

try {
  // Each part opens its own browser contexts, so they do not affect each other.
  await Promise.all([1440, 390].flatMap((width) => [settings(width), restartCount(width), usage(width), chat(width)]));
} finally { await browser.close(); }
console.log(`${checks - bad} of ${checks} checks passed`);
process.exit(bad ? 1 : 0);
