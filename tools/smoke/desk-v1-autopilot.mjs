#!/usr/bin/env node
// Autopilot in the campaign drawer, and what the calendar, the rail and To review
// say about it. Every Autopilot answer here comes from a fake server written from
// docs/DESK_AUTOPILOT_CONTRACT.md; nothing reaches a real workspace and nothing
// is posted.
//
// RUN   node tools/smoke/desk-v1-autopilot.mjs   (SHOTS=<dir> also saves PNGs)
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);
const SHOTS = process.env.SHOTS || '';
const PASS = 'fixture-passcode';
const NOW = '2026-12-07T09:00:00-08:00';
const ACTIVATED = '2026-12-07T17:00:00+00:00';
const OFF_LINE = 'Off: every post waits for your approval.';
const LIMITS_OFF = { code: 'limits_changed', reason: 'A limit was raised, so Autopilot is off until you activate it again.', at: ACTIVATED };
const BUDGET_403 = 'Only a person can remove or raise a set campaign budget. Send the existing budget unchanged.';
const WEEKLY = 'The weekly limit of 2 posts is used up.';
const OVER_BUDGET = 'The campaign budget has no room for this send.';
const characters = [
  { ref: 'global:writer', scope: 'global', name: 'writer', agent_name: 'Posy', display_name: 'Posy' },
  { ref: 'global:dave', scope: 'global', name: 'dave', agent_name: 'Dave', display_name: 'Dave' },
];

const boundsOf = (camp) => ({
  accounts: [...camp.plan.accounts], cadence: { ...camp.plan.cadence }, end: { ...camp.plan.end },
  term: {}, budget: { ...camp.how.budget },
});

function fixture() {
  const workspace = workspaceFromFixtures();
  const camp = workspace.campaigns.find((c) => c.id === 'camp-1');
  const project = workspace.projects.find((p) => p.id === camp.projectId);
  project.presence = { ...project.presence, desk_agent: 'global:writer' };
  camp.state = 'active';
  camp.term = null;
  camp.how = { ...camp.how, budget: { source: 'none', amount: 0 }, agent: null };
  camp.plan = { ...camp.plan, title: 'In their own words', how: camp.how, accounts: ['ch-x-ron'],
    cadence: { per_week: 4, min_gap_h: 24 }, end: { date: '2027-01-31', post_cap: 10 } };
  // Approved under the old flow, never switched on: it must read Off.
  camp.approval = { by: 'human', at: '2026-11-01T10:00:00+00:00', bounds: boundsOf(camp) };
  camp.autopilot = { enabled: false, off: null };
  workspace.campaigns = [camp];
  for (const account of workspace.accounts) {
    account.capability = 'api';
    account.health = 'ok';
    account.publish = { ready: true, reason: null, unattended_ok: true };
  }
  const piece = (id, state, day, body) => ({
    id, campaignId: camp.id, projectId: camp.projectId, kind: 'post', title: `Title ${id}`, body, assets: [], versions: [
      { id: `${id}-v`, channelId: 'ch-x-ron', state, body: '', approvalDigest: `d:${id}`, claims: [], claimsState: {},
        publishAt: `2026-12-${day}T10:00:00-08:00`, scheduledAt: `2026-12-${day}T10:00:00-08:00`,
        approved: state === 'scheduled' ? { by: 'human' } : null },
    ],
  });
  workspace.pieces = [
    piece('covered', 'needs_review', '08', 'Autopilot covers this one.'),
    piece('draft', 'drafting', '09', 'A draft Autopilot covers.'),
    piece('over', 'needs_review', '10', 'Over the weekly limit.'),
    piece('stuck', 'scheduled', '11', 'Approved, but the budget is used up.'),
    piece('held', 'drafting', '12', 'A draft held for your approval.'),
  ];
  return workspace;
}

// The server's side of the contract, as far as the screens read it.
function server() {
  const workspace = fixture();
  const camp = workspace.campaigns[0];
  const log = [];
  const srv = { workspace, camp, log, patchStatus: 200 };
  const version = (id) => workspace.pieces.find((p) => p.versions[0].id === id);
  const row = (piece, extra) => {
    const v = piece.versions[0];
    return { piece_id: piece.id, version_id: v.id, campaign_id: camp.id, account_id: v.channelId,
      text: piece.body, state: v.state, scheduled_at: v.scheduledAt, status: 'waiting_for_you', via: null,
      send_at: null, reason: 'This version needs your approval.', code: 'waiting_for_approval', in_queue: true, ...extra };
  };
  const sends = (piece) => row(piece, { status: 'will_send', via: 'autopilot', send_at: piece.versions[0].scheduledAt,
    reason: null, code: null, in_queue: false });
  srv.rows = (perWeek) => {
    const rows = [];
    let used = 0;
    for (const id of ['covered-v', 'draft-v', 'over-v']) {
      const piece = version(id);
      if (used < perWeek) { rows.push(sends(piece)); used += 1; }
      else rows.push(row(piece, { reason: WEEKLY, code: 'weekly_ceiling' }));
    }
    rows.push(row(version('stuck-v'), { reason: OVER_BUDGET, code: 'campaign_budget' }));
    rows.push(row(version('held-v'), { reason: 'This version needs your approval.', code: 'review_required' }));
    return rows;
  };
  const review = () => {
    const on = camp.autopilot.enabled;
    const rows = on ? srv.rows(camp.plan.cadence.per_week) : workspace.pieces.map((piece) => row(piece,
      { in_queue: piece.versions[0].state === 'needs_review' }));
    return { as_of: ACTIVATED, versions: rows,
      campaigns: { [camp.id]: on ? { weekly_count: 1, per_week: camp.plan.cadence.per_week } : {} } };
  };
  srv.handle = (route) => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
    const json = (body, status = 200) => route.fulfill({ status, json: body });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
    if (path === '/api/projects') return json(workspace.projects.map((p) => ({ ...p, status: 'active', activity_log: [], backlog: [] })));
    if (path === '/api/characters') return json(characters);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch { /* none */ }
    if (method !== 'GET') log.push({ method, path, body });
    if (path === '/api/desk/workspace') return json(workspace);
    if (path === '/api/desk/pieces' && method === 'GET') return json(workspace.pieces);
    if (path === '/api/desk/review' && method === 'GET') return json(review());
    const base = `/api/desk/campaigns/${camp.id}`;
    if (path === `${base}/autopilot/preview`) {
      const waiting = ['over-v', 'stuck-v'];
      const rows = srv.rows(body.per_week).map((r) => (!body.include_waiting && waiting.includes(r.version_id)
        ? { ...r, status: 'waiting_for_you', via: null, send_at: null } : r));
      return json({ as_of: ACTIVATED, through: '2026-12-21T17:00:00+00:00', waiting, destinations: {},
        confirmation: `confirm-${body.per_week}-${body.include_waiting}`, versions: rows });
    }
    if (path === `${base}/autopilot/activate`) {
      if (body.passcode !== PASS) return json({ error: 'bad_passcode' }, 403);
      Object.assign(camp.plan, { accounts: body.accounts, cadence: { ...camp.plan.cadence, per_week: body.per_week },
        end: { date: body.end_date, post_cap: body.post_cap } });
      camp.approval = { by: 'human', at: ACTIVATED, bounds: boundsOf(camp) };
      camp.autopilot = { enabled: true, by: 'human', at: ACTIVATED, agent: body.agent };
      return json(camp);
    }
    if (path === `${base}/autopilot/off`) {
      camp.autopilot = { enabled: false, off: { code: 'turned_off', reason: 'You turned Autopilot off.', at: ACTIVATED } };
      return json(camp);
    }
    if (path === base && method === 'PATCH') {
      if (srv.patchStatus === 403) return json({ error: BUDGET_403 }, 403);
      const raised = body.plan && camp.autopilot.enabled && body.plan.cadence.per_week > camp.plan.cadence.per_week;
      if (body.plan) camp.plan = body.plan;
      if (body.how) camp.how = body.how;
      // The server keeps the approved bounds equal to what was last saved.
      if (camp.approval) camp.approval = { ...camp.approval, bounds: boundsOf(camp) };
      if (raised) camp.autopilot = { enabled: false, off: LIMITS_OFF };
      return json(camp);
    }
    if (/\/chat(\/read)?$/.test(path)) return json({ agent: null, thread: [] });
    if (method === 'GET') return json({ thread: [], library: [] });
    return route.abort();
  };
  return srv;
}

let shots = 0;
async function shot(page, name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: resolve(SHOTS, `${name}.png`) });
  shots += 1;
}

async function run(viewport, theme) {
  const { width } = viewport;
  const phone = width < 700;
  const tag = `${theme}_${width}`;
  const context = await chromium.launchPersistentContext('', {
    viewport, timezoneId: 'America/Los_Angeles', isMobile: phone, hasTouch: phone,
  });
  try {
    const page = context.pages()[0];
    page.setDefaultTimeout(6000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.clock.setFixedTime(new Date(NOW));
    await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
    const srv = server();
    const { camp, log } = srv;
    await page.route('**/*', srv.handle);
    await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
    await deskLoaded(page);
    await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
    await page.evaluate(() => window.sidebarNav('social'));
    const calendar = page.locator('.desk-v1-calendar-home');
    await calendar.waitFor();

    const block = page.locator('[data-campaign-editor="launch"] [data-ap]');
    const $ = (selector) => block.locator(selector);
    const posts = (path) => log.filter((r) => r.path.endsWith(path));
    const patches = () => log.filter((r) => r.method === 'PATCH' && r.path === `/api/desk/campaigns/${camp.id}`);
    const sheet = page.locator('.desk-v1-rules-confirm-overlay');
    const passInput = page.locator('[id^="hp-passcode-"]');
    const openBlock = async () => {
      await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'launch' }), camp.id);
      await block.waitFor();
    };
    const backHome = async () => {
      await page.evaluate(() => window.deskV1JumpTo('home', {}));
      await calendar.waitFor();
    };
    const readable = async (selector) => {
      const ratio = await page.locator(selector).first().evaluate((node) => {
        const rgb = (value) => (value.match(/[\d.]+/g) || []).map(Number);
        const lum = ([r, g, b]) => [r, g, b].map((c) => { const s = c / 255; return s <= .03928 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4; })
          .reduce((sum, c, i) => sum + c * [.2126, .7152, .0722][i], 0);
        let behind = node;
        while (behind && (rgb(getComputedStyle(behind).backgroundColor)[3] ?? 1) === 0) behind = behind.parentElement;
        const a = lum(rgb(getComputedStyle(node).color));
        const b = lum(rgb(getComputedStyle(behind || document.body).backgroundColor));
        return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
      });
      assert.ok(ratio >= 3, `${selector} is readable in ${theme}: contrast ${ratio.toFixed(2)}`);
    };
    const fits = async (what) => {
      const over = await block.evaluate((node) => {
        const box = node.getBoundingClientRect();
        return [...node.querySelectorAll('input, button, li, p, label')]
          .filter((n) => n.getClientRects().length && n.getBoundingClientRect().right > box.right + 1)
          .map((n) => n.outerHTML.slice(0, 80));
      });
      assert.deepEqual(over, [], `${what}: nothing runs past the drawer at ${width}`);
    };
    // Enter and Space on a focused button must do nothing at all.
    const keysRefused = async (button, nothingHappened) => {
      for (const key of ['Enter', ' ']) {
        await button.focus();
        await page.keyboard.press(key);
        await page.waitForTimeout(80);
        await nothingHappened(key === ' ' ? 'Space' : key);
      }
    };

    // ── off by default ──
    await calendar.locator('[data-home-campaign="camp-1"]').first().waitFor({ state: 'attached' });
    assert.equal(await calendar.locator('[data-ap-rail]').count(), 0, 'no rail mark while off');
    assert.equal(await calendar.locator('[data-ap-mark]').count(), 0, 'no card marks while off');
    await openBlock();
    assert.equal(await $('[data-ap-state="off"]').count(), 1, 'an old approval with no Autopilot mark shows Off');
    assert.match(await $('[data-ap-state="off"]').innerText(), /Off: every post waits for your approval\. On: posts inside these limits go out at their time without asking\./);
    assert.match(await page.locator('[data-campaign-preview="launch"]').innerText(), /Off: every post waits/);
    assert.equal(await page.getByRole('button', { name: /Start campaign|Approve the new bounds|Approve limits/ }).count(), 0, 'the old Start and approval controls are gone');
    assert.equal(await $('[data-agent-button], .desk-v1-agent-button').count(), 0, 'no Ask button acts on this block');
    await page.getByText('Autopilot is switched on and off by you').first().waitFor();
    await fits('settings');
    await readable('[data-ap] .dc-ap-note');
    await shot(page, `autopilot-off_${tag}`);

    // ── settings validate ──
    const bad = async (change, message) => {
      await change();
      await $('[data-ap-preview]').click();
      assert.match(await $('[data-ap-error]').innerText(), message);
    };
    await bad(() => $('[data-ap-account="ch-x-ron"]').uncheck(), /Tick at least one account/);
    await $('[data-ap-account="ch-x-ron"]').check();
    // A typed number counts once it is committed, by leaving the field.
    const field = async (name, value) => {
      const input = $(`[data-ap-field="${name}"]`);
      await input.fill(value);
      await input.blur();
    };
    await bad(() => field('per_week', '0'), /whole number, 1 or more/);
    await field('per_week', '3');
    await bad(() => field('end_date', ''), /Pick an end date/);
    await bad(() => field('end_date', '2026-01-01'), /end date has passed/);
    await field('end_date', '2027-01-31');
    await bad(() => field('post_cap', '0'), /total cap is a whole number/);
    await field('post_cap', '10');
    assert.equal(posts('/autopilot/preview').length, 0, 'nothing is sent while a setting is wrong');

    // ── preview ──
    await $('[data-ap-preview]').click();
    await $('[data-ap-goes]').waitFor();
    assert.deepEqual(posts('/autopilot/preview')[0].body, { accounts: ['ch-x-ron'], per_week: 3, end_date: '2027-01-31',
      post_cap: 10, agent: 'global:writer', include_waiting: false });
    assert.match(await $('[data-ap-goes]').innerText(), /Autopilot covers this one\.[\s\S]*A draft Autopilot covers\./);
    assert.match(await $('[data-ap-goes]').innerText(), /Dec 8.*10:00/);
    assert.match(await $('[data-ap-waits]').innerText(), new RegExp(OVER_BUDGET.replace(/\./g, '\\.')));
    assert.match(await $('[data-ap-budget]').innerText(), /No campaign budget is set, so posts that cost money wait for you/);
    assert.equal(await $('[data-ap-include]').isChecked(), false, 'the waiting box starts unticked');
    assert.match(await $('[data-ap-waiting]').innerText(), /Also send the 2 posts already waiting[\s\S]*Over the weekly limit\./);
    await $('[data-ap-include]').check();
    await page.waitForFunction(() => !document.querySelector('[data-ap-include]')?.disabled);
    assert.equal(posts('/autopilot/preview').at(-1).body.include_waiting, true, 'ticking reads the preview again');
    await $('[data-ap-include]').uncheck();
    await page.waitForFunction(() => !document.querySelector('[data-ap-include]')?.disabled);
    await fits('preview');
    await shot(page, `autopilot-preview_${tag}`);

    // ── Activate, Confirm, passcode ──
    await keysRefused($('[data-ap-activate]'), async (key) => assert.equal(await sheet.count(), 0, `${key} does not Activate`));
    await $('[data-ap-activate]').click();
    await sheet.waitFor();
    const said = await sheet.innerText();
    assert.match(said, /at most 3 posts a week/);
    assert.match(said, /until .*Jan.*2027/);
    assert.match(said, /at most 10 posts in total/);
    assert.match(said, /The 2 posts already waiting stay waiting/);
    assert.match(said, /Posy drafts/);
    await shot(page, `autopilot-confirm_${tag}`);
    await keysRefused(sheet.locator('[data-confirm-accept]'), async (key) => {
      assert.equal(await sheet.count(), 1, `${key} does not Confirm`);
      assert.equal(await passInput.count(), 0, `${key} asks for no passcode`);
    });
    assert.equal(posts('/autopilot/activate').length, 0, 'nothing activated by the keyboard');
    // A wrong passcode keeps the prompt open; Cancel leaves Autopilot off.
    await sheet.locator('[data-confirm-accept]').click();
    await passInput.waitFor();
    await passInput.fill('not-the-passcode');
    await passInput.press('Enter');
    await page.getByText('Wrong dashboard passcode').waitFor();
    assert.equal(await passInput.count(), 1, 'the prompt stays for a retry');
    await page.locator('.modal-window[data-modal-id^="__human-proof-"] .btn-secondary').click();
    await passInput.waitFor({ state: 'detached' });
    assert.equal(camp.autopilot.enabled, false);
    assert.equal(await $('[data-ap-state="preview"]').count(), 1, 'Cancel leaves the preview, not switched on');
    assert.equal(posts('/autopilot/activate').length, 1, 'only the refused attempt was sent');
    await $('[data-ap-activate]').click();
    await sheet.locator('[data-confirm-accept]').click();
    await passInput.waitFor();
    await passInput.fill(PASS);
    await passInput.press('Enter');
    await $('[data-ap-state="on"]').waitFor();
    assert.equal(posts('/autopilot/activate').length, 2);
    const sent = posts('/autopilot/activate')[1].body;
    assert.equal(sent.passcode, PASS);
    assert.equal(sent.confirmation, 'confirm-3-false');
    assert.equal(sent.include_waiting, false);

    // ── on-state readout ──
    await $('[data-ap-week]').waitFor();
    await page.waitForFunction(() => /This week: 1 of 3 posts/.test(document.querySelector('[data-ap-week]')?.textContent || ''));
    assert.match(await $('[data-ap-by]').innerText(), /Turned on by you, .*Dec 7.*Posy drafts\./);
    assert.equal(await $('[data-ap-next] li').count(), 3, 'the next three sends');
    assert.match(await $('[data-ap-waits-count]').innerText(), /2 posts wait for you/);
    await fits('on');
    await readable('[data-ap] [data-ap-state="on"]');
    await shot(page, `autopilot-on_${tag}`);

    // ── rail, cards and To review ──
    await backHome();
    await calendar.locator('[data-ap-rail]').waitFor({ state: 'attached' });
    assert.match(await calendar.locator('[data-ap-rail]').getAttribute('title'), /Autopilot is on/);
    const entry = (id) => calendar.locator(`.dc-days [data-home-post="${id}"]`).first();
    await entry('covered').locator('[data-ap-mark="sends"]').waitFor({ state: 'attached' });
    assert.match(await entry('covered').locator('[data-ap-mark="sends"]').textContent(), /^Autopilot sends this .*Dec 8.*10:00/);
    assert.equal(await entry('covered').locator('[data-home-status]').getAttribute('data-home-status'), 'scheduled');
    assert.equal(await entry('stuck').locator('[data-ap-mark="waits"]').textContent(), OVER_BUDGET);
    if (!phone) await readable('.dc-days [data-ap-mark="waits"]');
    await shot(page, `autopilot-calendar_${tag}`);
    await calendar.locator('[data-home-filter="review"]').click();
    const cards = calendar.locator('[data-rq-card]');
    await page.waitForFunction(() => document.querySelectorAll('[data-rq-card]').length === 2 && document.querySelector('[data-rq-held]'));
    assert.deepEqual(await cards.evaluateAll((nodes) => nodes.map((n) => n.dataset.rqCard)), ['stuck-v', 'held-v'], 'covered posts are not in the queue');
    const stuck = calendar.locator('[data-rq-card="stuck-v"]');
    assert.equal(await stuck.locator('[data-rq-held]').textContent(), OVER_BUDGET);
    assert.equal(await stuck.locator('[data-rq-approve]').count(), 0, 'an approved row in the queue offers no Approve');
    assert.equal(await calendar.locator('[data-rq-card="held-v"] [data-rq-approve]').count(), 0, 'a draft offers no Approve');
    assert.equal(await calendar.locator('[data-rq-card="held-v"] .dc-rq-actions [data-home-open-piece]').count(), 1, 'a draft opens in the composer');
    assert.equal(await calendar.locator('[data-rq-all]').isDisabled(), true, 'Approve all has nothing to take');
    await shot(page, `autopilot-review_${tag}`);
    await calendar.locator('[data-home-filter="all"]').click();

    // ── lower: saves at once and names what it sends back ──
    await openBlock();
    await $('[data-ap-state="on"]').waitFor();
    await field('per_week', '1');
    await $('[data-ap-sent-back]').waitFor();
    assert.equal(patches().length, 1, 'a lower limit saves at once');
    assert.equal(patches()[0].body.plan.cadence.per_week, 1);
    assert.match(await $('[data-ap-sent-back]').innerText(), /2 posts now wait for you[\s\S]*A draft Autopilot covers\.[\s\S]*Over the weekly limit\./);
    await fits('sent back');
    await shot(page, `autopilot-lowered_${tag}`);

    // ── raise: warns first, then turns Autopilot off ──
    await field('per_week', '6');
    await $('[data-ap-raise]').waitFor();
    assert.match(await $('[data-ap-raise]').innerText(), /Posts a week 1 to 6[\s\S]*turns Autopilot off until you activate it again/);
    assert.equal(patches().length, 1, 'nothing is saved before the warning is accepted');
    await $('[data-ap-raise-keep]').click();
    assert.equal(await $('[data-ap-field="per_week"]').inputValue(), '1');
    assert.equal(patches().length, 1);
    await field('per_week', '6');
    await shot(page, `autopilot-raise_${tag}`);
    await $('[data-ap-raise-save]').click();
    await $('[data-ap-state="off"]').waitFor();
    assert.equal(patches().length, 2);
    assert.match(await $('[data-ap-off-reason]').innerText(), /A limit was raised/);
    await backHome();
    const banner = calendar.locator('[data-ap-banner="camp-1"]');
    assert.match(await banner.innerText(), /Autopilot is off for In their own words\..*A limit was raised/s);
    await readable('[data-ap-banner] > span');
    await shot(page, `autopilot-held_${tag}`);
    await banner.locator('[data-ap-open]').click();
    await block.waitFor();

    // ── paused wins in wording; Turn off is one confirm, no passcode ──
    camp.autopilot = { enabled: true, by: 'human', at: ACTIVATED, agent: 'global:writer' };
    camp.state = 'paused';
    await page.evaluate((next) => {
      const live = window.DeskV1Store.state().campaigns[0];
      Object.assign(live, { state: next.state, autopilot: next.autopilot });
    }, camp);
    await backHome();
    assert.match(await calendar.locator('[data-ap-rail]').getAttribute('title'), /^Paused\. Autopilot sends nothing/);
    await openBlock();
    assert.match(await $('[data-ap-state="on"]').innerText(), /paused: nothing is sent until you resume/);
    await $('[data-ap-turn-off]').click();
    await sheet.waitFor();
    await sheet.locator('[data-confirm-accept]').click();
    await $('[data-ap-state="off"]').waitFor();
    assert.equal(await passInput.count(), 0, 'Turn off asks for no passcode');
    assert.equal(posts('/autopilot/off').length, 1);

    // ── the server's refusal of a budget change is shown ──
    srv.patchStatus = 403;
    await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'limits' }), camp.id);
    await page.locator('[data-how-budget-btn="own"]').click();
    await page.getByText(BUDGET_403).first().waitFor();

    assert.deepEqual(errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)), [], 'no page errors');
    console.log(`  ok ${tag}`);
  } finally {
    await context.close();
  }
}

for (const theme of ['warm', 'dark']) {
  await run({ width: 1440, height: 900 }, theme);
  await run({ width: 390, height: 844 }, theme);
}
console.log(`desk-v1-autopilot: PASS (1440 and 390, warm and dark; fake server only${shots ? `; ${shots} screenshots` : ''})`);
