#!/usr/bin/env node
// Fenn's "additional findings" 8 to 16 on unit 14b (2026-12-08 review), one
// scenario each, against the fake server in _desk-autopilot-fake.mjs.
//
// RUN   node tools/smoke/desk-v1-autopilot-followups.mjs        (all)
//       node tools/smoke/desk-v1-autopilot-followups.mjs 8 12   (some)
import assert from 'node:assert/strict';
import { boot, version } from './_desk-autopilot-fake.mjs';

const settle = (page, ms = 400) => page.waitForTimeout(ms);
const open = [];
const start = async (options) => { const t = await boot(options); open.push(t); return t; };

async function switchedOn(options = {}) {
  const t = await start(options);
  t.srv.turnOn();
  await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
  return t;
}
async function toPreview(t) {
  await t.openBlock();
  await t.$('[data-ap-preview]').click();
  await t.$('[data-ap-activate]').waitFor();
}
async function toConfirm(t) {
  await toPreview(t);
  await t.$('[data-ap-activate]').click();
  await t.sheet.waitFor();
}
const reload = (t) => t.page.evaluate(() => window.DeskV1Store.load({ force: true }));
const tick = (t) => t.page.evaluate(() => window.DeskV1AutopilotMarks.refresh());
const homeAgain = async (t) => { await reload(t); await t.home(); await tick(t); await settle(t.page, 200); };

const scenarios = {
  // 8. Calendar chips and the drawer count.
  8: [
    async function eachAccountOnAChipSaysItsOwnOutcome() {
      const t = await switchedOn({ mutate: (ws) => {
        const piece = ws.pieces.find((p) => p.id === 'covered');
        piece.versions.push(version('covered-v2', 'ch-x-clayrune', 'needs_review', piece.versions[0].publishAt));
        ws.pieces = ws.pieces.filter((p) => p.id === 'covered');
        ws.campaigns[0].how.budget = { source: 'own', amount: 100 };
      } });
      await homeAgain(t);
      const chip = t.calendar.locator('[data-home-post="covered"]').first();
      await chip.waitFor();
      const marks = await chip.locator('[data-ap-mark]').allInnerTexts();
      assert.equal(marks.length, 2, `one mark per account, saw ${JSON.stringify(marks)}`);
      assert.ok(marks.some((m) => /@ron/.test(m) && /Autopilot sends this/.test(m)), 'the covered account says it sends');
      assert.ok(marks.some((m) => /@clayrune/.test(m) && /outside the Autopilot limits/.test(m)), 'the other says why it waits');
    },
    async function aBudgetRefusalShowsWithoutAutopilot() {
      const t = await start({ mutate: (ws) => {
        ws.pieces = ws.pieces.filter((p) => p.id === 'stuck');
        ws.campaigns[0].how.budget = { source: 'own', amount: 0.01 };   // an X post costs more
      } });
      await homeAgain(t);
      const chip = t.calendar.locator('[data-home-post="stuck"]').first();
      await chip.waitFor();
      assert.match(await chip.innerText(), /budget/i, 'the card says the budget holds it');
    },
    async function theDrawerCountsWhatTheServerQueues() {
      const t = await switchedOn({ mutate: (ws) => {
        ws.pieces = ws.pieces.filter((p) => ['covered', 'stuck'].includes(p.id));
        ws.accounts.find((a) => a.id === 'ch-x-ron').publish = { ready: false, reason: 'signed out', unattended_ok: false };
      } });
      await t.page.evaluate(() => window.deskV1Nav('campaign', { campaignId: 'camp-1', panel: 'launch' }));
      await t.block.waitFor();
      await tick(t);
      await settle(t.page, 300);
      const summary = await t.page.evaluate(() => document.body.innerText.match(/\d+ dated posts · \d+ to review · \d+ with no date/)?.[0]);
      assert.match(summary || '', /· 2 to review ·/, `the server's queue is two posts: ${summary}`);
    },
  ],

  // 9. A sibling the server held after "send to review".
  9: [
    async function aHeldSiblingAppearsInReview() {
      const t = await switchedOn({ mutate: (ws) => {
        const piece = ws.pieces.find((p) => p.id === 'covered');
        piece.versions.push(version('covered-v2', 'ch-x-clayrune', 'drafting', piece.versions[0].publishAt));
        ws.pieces = ws.pieces.filter((p) => p.id === 'covered');
      } });
      await homeAgain(t);
      t.srv.workspace.pieces[0].versions[1].state = 'needs_review';
      assert.equal(await t.page.evaluate(() => window.DeskV1Store.state().families[0].versions[1].state), 'drafting');
      await tick(t);
      assert.equal(await t.page.evaluate(() => window.DeskV1Store.state().families[0].versions[1].state), 'needs_review');
    },
  ],

  // 10. Destinations are named by what the server will bind.
  10: [
    async function twoAccountsWithOneLabelAreToldApart() {
      const t = await start({ mutate: (ws) => {
        for (const a of ws.accounts.filter((x) => x.platform === 'x')) a.label = 'Our X';
        ws.campaigns[0].plan.accounts = ['ch-x-ron', 'ch-x-clayrune'];
      } });
      await toConfirm(t);
      const lines = await t.sheet.locator('[data-ap-destination]').allInnerTexts();
      assert.equal(lines.length, 2);
      assert.ok(lines.some((l) => l.includes('@ron')) && lines.some((l) => l.includes('@clayrune')), `identities named: ${JSON.stringify(lines)}`);
      assert.ok(lines.every((l) => /signed in with/.test(l)), `the sign-in named: ${JSON.stringify(lines)}`);
    },
  ],

  // 11. Next sends go in the order of the real times.
  11: [
    async function nextSendsSortByTime() {
      const t = await start({ mutate: (ws) => {
        ws.pieces = ws.pieces.filter((p) => ['covered', 'draft'].includes(p.id));
        ws.campaigns[0].how.budget = { source: 'own', amount: 100 };
      } });
      // The same instants, written with offsets that put the strings in the wrong order.
      const when = (ms, hours) => {
        const d = new Date(ms + hours * 3600000).toISOString().slice(0, 19);
        return `${d}${hours < 0 ? '-' : '+'}${String(Math.abs(hours)).padStart(2, '0')}:00`;
      };
      t.srv.sendAtOf = (id, ms) => (id === 'covered' ? when(ms, 14) : when(ms, -12));
      t.srv.turnOn();
      await t.page.evaluate((next) => Object.assign(window.DeskV1Store.state().campaigns[0], next), t.srv.v1());
      await t.openBlock();
      await t.$('[data-ap-next] li').first().waitFor();
      const order = await t.$('[data-ap-next] li').allInnerTexts();
      assert.match(order[0], /Autopilot covers this one/, `earlier post first: ${JSON.stringify(order)}`);
      assert.match(order[1], /A draft Autopilot covers/);
    },
  ],

  // 12. An ended campaign says so; the last day posts through its end.
  12: [
    async function endedWinsOverOn() {
      const t = await switchedOn();
      await t.page.evaluate(() => { window.DeskV1Store.state().campaigns[0].state = 'completed'; });
      await t.openBlock();
      await t.$('[data-ap-state="ended"]').waitFor();
      assert.match(await t.block.innerText(), /has ended/);
      assert.equal(await t.$('[data-ap-state="on"]').count(), 0);
      await t.home();
      const rail = t.page.locator('[data-ap-rail]').first();
      await rail.waitFor();
      assert.match(await rail.getAttribute('title'), /Ended/);
    },
    async function theLastDayPostsThroughTheEndDay() {
      const t = await switchedOn();
      await t.page.evaluate(() => {
        window.DeskV1Store.state().campaigns[0].term = { index: 1, starts: '2026-11-07', ends: '2026-12-07', post_cap: 10 };
      });
      await t.openBlock();
      const host = t.page.locator('[data-campaign-editor="launch"]');
      const text = await host.innerText();
      assert.match(text, /last day of this term: posts go out through the end of today/);
      assert.doesNotMatch(text, /This term has ended, so posts wait/);
    },
  ],

  // 13. A legacy campaign with no approval on file is approved by the renew action.
  13: [
    async function renewApprovesTheLimitsFirst() {
      const t = await start({ mutate: (ws) => {
        Object.assign(ws.campaigns[0], { term: { index: 1, starts: '2026-11-01', ends: '2026-12-01', post_cap: 10 }, approved: null });
        ws.campaigns[0].goal = { ...ws.campaigns[0].goal, deadline: '2027-03-01' };
      } });
      await t.openPanel('launch');
      await t.page.locator('[data-renew-term]').click();
      await t.sheet.waitFor();
      assert.match(await t.sheet.innerText(), /None of this campaign.s limits have been approved yet/);
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.passcode();
      await settle(t.page, 500);
      const paths = t.log.filter((r) => r.method !== 'GET').map((r) => r.path.split('/').pop());
      assert.ok(paths.includes('approve'), `approve is requested: ${JSON.stringify(paths)}`);
      assert.ok(!paths.includes('renew') || paths.indexOf('approve') < paths.indexOf('renew'), 'and comes before renew');
    },
  ],

  // 14. Settings and saves.
  14: [
    async function settingsLockWhileAPreviewIsOut() {
      const t = await start();
      let release;
      t.srv.hold.preview = new Promise((resolve) => { release = resolve; });
      await t.openBlock();
      await t.$('[data-ap-preview]').click();
      await settle(t.page, 200);
      assert.equal(await t.$('[data-ap-field="per_week"]').isDisabled(), true, 'the fields are locked');
      release();
      delete t.srv.hold.preview;
      await t.$('[data-ap-activate]').waitFor();
    },
    async function aLatePreviewAfterTheDrawerClosedIsDropped() {
      const t = await start();
      let release;
      t.srv.hold.preview = new Promise((resolve) => { release = resolve; });
      await t.openBlock();
      await t.$('[data-ap-preview]').click();
      await settle(t.page, 200);
      await t.home();
      await t.openBlock();
      release();
      delete t.srv.hold.preview;
      await settle(t.page, 500);
      assert.equal(await t.$('[data-ap-activate]').count(), 0, 'the late reply did not open a preview');
      assert.equal(await t.$('[data-ap-preview]').count(), 1);
    },
    async function reopeningStartsFromACleanForm() {
      const t = await start();
      await t.openBlock();
      await t.$('[data-ap-field="per_week"]').fill('9');
      await t.$('[data-ap-field="per_week"]').blur();
      await t.home();
      await t.openBlock();
      assert.equal(await t.$('[data-ap-field="per_week"]').inputValue(), '4');
    },
    async function limitSavesAreSerialized() {
      const t = await switchedOn();
      await t.openBlock();
      let release;
      t.srv.hold.patch = new Promise((resolve) => { release = resolve; });
      await t.field('per_week', '3');
      await settle(t.page, 200);
      await t.field('per_week', '2');
      await settle(t.page, 300);
      assert.equal(t.sent('patch').length, 1, 'one save in flight, the next waits');
      release();
      delete t.srv.hold.patch;
      await settle(t.page, 700);
      assert.equal(t.sent('patch').length, 2);
      assert.equal(t.camp.plan.cadence.per_week, 2, 'the later save wins');
    },
    async function aFailedSaveRestoresThePlanAsOfItsOwnStart() {
      const t = await switchedOn();
      await t.openBlock();
      await t.field('per_week', '3');
      await settle(t.page, 500);
      t.srv.fault.patch = 'error';
      await t.field('per_week', '2');
      await settle(t.page, 600);
      assert.equal(await t.page.evaluate(() => window.DeskV1Store.state().campaigns[0].plan.cadence.per_week), 3,
        'back to what was saved just before, not to the first value');
      assert.equal(await t.$('[data-ap-field="per_week"]').inputValue(), '3');
    },
  ],

  // 15. Copy.
  15: [
    async function theOffSentenceAppearsOnce() {
      const t = await start();
      await t.openBlock();
      const text = await t.page.locator('body').innerText();
      assert.equal((text.match(/every post waits for your approval/gi) || []).length, 1, text);
    },
    async function noBudgetSaysPaidAutopilotPostsWait() {
      const t = await start();
      await t.openBlock();
      const note = await t.$('[data-ap-budget]').innerText();
      assert.match(note, /Autopilot posts that cost money wait/);
      assert.match(note, /approve yourself still go out/);
    },
  ],

  // 16. No Ask on the sheets only a person answers.
  16: [
    async function confirmAndPasscodeSheetsCarryNoAsk() {
      const t = await start();
      await toConfirm(t);
      await settle(t.page, 300);
      assert.equal(await t.sheet.locator('.desk-v1-agent-button').count(), 0, 'no Ask on the confirm sheet');
      await t.sheet.locator('[data-confirm-accept]').click();
      await t.passInput.waitFor();
      await settle(t.page, 300);
      assert.equal(await t.page.locator('.modal-window[data-modal-id^="__human-proof-"] .desk-v1-agent-button').count(), 0,
        'no Ask on the passcode sheet');
      await t.cancelPasscode();
    },
  ],
};

const wanted = process.argv.slice(2);
let failed = 0;
let ran = 0;
for (const [item, list] of Object.entries(scenarios)) {
  if (wanted.length && !wanted.includes(item)) continue;
  for (const scenario of list) {
    ran += 1;
    try {
      await scenario();
      const errors = open.flatMap((t) => t.errors).filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
      assert.deepEqual(errors, [], 'no page errors');
      console.log(`  ok   ${item} ${scenario.name}`);
    } catch (error) {
      failed += 1;
      console.log(`  FAIL ${item} ${scenario.name}: ${String(error.message).split('\n').slice(0, 6).join(' | ')}`);
    } finally {
      for (const t of open.splice(0)) await t.context.close().catch(() => {});
    }
  }
}
console.log(`desk-v1-autopilot-followups: ${failed ? 'FAIL' : 'PASS'} (${ran - failed} of ${ran}; fake server)`);
process.exit(failed ? 1 : 0);
