#!/usr/bin/env node
// Autopilot in the campaign drawer, and what the calendar, the rail and To review
// say about it. Every Autopilot answer here comes from the shared fake server in
// _desk-autopilot-fake.mjs, which is written from the real server code
// (mc/desk_autopilot.py and friends) and sends only fields the real server sends.
// Nothing reaches a real workspace and nothing is posted. desk-v1-live-autopilot.mjs
// runs the same block against the real routes.
//
// RUN   node tools/smoke/desk-v1-autopilot.mjs   (SHOTS=<dir> also saves PNGs)
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { boot, PASS, LIMIT_RAISED, BUDGET_403 } from './_desk-autopilot-fake.mjs';

const SHOTS = process.env.SHOTS || '';
const OFF_LINE = 'Off: every post waits for your approval.';
const CEILING = 'the weekly ceiling is reached (3 of 3 in the last 7 days)';

let shots = 0;
async function shot(page, name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: resolve(SHOTS, `${name}.png`) });
  shots += 1;
}

// A budget is set so that Autopilot's X posts are not held for want of one; the
// no-budget wording has its own scenario in desk-v1-autopilot-followups.mjs.
const withBudget = (ws) => { ws.campaigns[0].how.budget = { source: 'own', amount: 5 }; };

async function run(viewport, theme) {
  const { width } = viewport;
  const phone = width < 700;
  const tag = `${theme}_${width}`;
  const t = await boot({ width, height: viewport.height, theme, mutate: withBudget });
  try {
    const { page, srv, camp, log, errors, calendar } = t;
    const { block, $, sheet, passInput } = t;
    const posts = (path) => log.filter((r) => r.path.endsWith(path));
    const patches = () => log.filter((r) => r.method === 'PATCH' && r.path === `/api/desk/campaigns/${camp.id}`);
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
    // The sentence is said once across the drawer: Off in its summary line, On in the block.
    assert.match(await $('[data-ap-state="off"]').innerText(), /Once switched on, posts inside these limits go out at their time without asking\./);
    assert.match(await page.locator('[data-campaign-preview="launch"]').innerText(), new RegExp(OFF_LINE.replace(/[.]/g, '\.')));
    assert.equal(((await page.locator('body').innerText()).match(/every post waits for your approval/gi) || []).length, 1, 'the Off sentence appears once');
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
    // Posts already waiting are left out unless the box is ticked, so only the one a
    // person approved by hand would go out.
    assert.match(await $('[data-ap-goes]').innerText(), /Would go out \(1\)[\s\S]*Dec 11.*10:00[\s\S]*Approved by hand earlier\./);
    assert.match(await $('[data-ap-waits]').innerText(), /Would wait for you \(4\)[\s\S]*Autopilot covers this one\.[\s\S]*left out at activation/);
    assert.match(await $('[data-ap-budget]').innerText(), /Spending up to \$5/);
    assert.equal(await $('[data-ap-include]').isChecked(), false, 'the waiting box starts unticked');
    assert.match(await $('[data-ap-waiting]').innerText(), /Also send the 4 posts already waiting[\s\S]*Over the weekly limit\./);
    await $('[data-ap-waiting] label span').click();
    await page.waitForFunction(() => document.querySelector('[data-ap-include]')?.checked && !document.querySelector('[data-ap-include]').disabled);
    assert.equal(posts('/autopilot/preview').at(-1).body.include_waiting, true, 'ticking reads the preview again');
    assert.match(await $('[data-ap-goes]').innerText(), /Would go out \(3\)[\s\S]*Autopilot covers this one\.[\s\S]*A draft Autopilot covers\./);
    assert.match(await $('[data-ap-goes]').innerText(), /Dec 8.*10:00/);
    assert.match(await $('[data-ap-waits]').innerText(), new RegExp(CEILING.replace(/[().]/g, (c) => `\\${c}`)));
    await $('[data-ap-waiting] label span').click();
    await page.waitForFunction(() => !document.querySelector('[data-ap-include]')?.checked && !document.querySelector('[data-ap-include]').disabled);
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
    assert.match(said, /The 4 posts already waiting stay waiting/);
    assert.match(said, /@ron.*signed in with x\.oauth\.ch-x-ron/);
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
    assert.equal(srv.v1().autopilot.enabled, false);
    assert.equal(await $('[data-ap-state="preview"]').count(), 1, 'Cancel leaves the preview, not switched on');
    assert.equal(posts('/autopilot/activate').length, 1, 'only the refused attempt was sent');
    // Tick the waiting box this time, so the posts Autopilot covers are the ones the calendar shows.
    await $('[data-ap-waiting] label span').click();
    await page.waitForFunction(() => document.querySelector('[data-ap-include]')?.checked && !document.querySelector('[data-ap-include]').disabled);
    await $('[data-ap-activate]').click();
    assert.match(await sheet.innerText(), /The 4 posts already waiting are included/);
    await sheet.locator('[data-confirm-accept]').click();
    await passInput.waitFor();
    await passInput.fill(PASS);
    await passInput.press('Enter');
    await $('[data-ap-state="on"]').waitFor();
    assert.equal(posts('/autopilot/activate').length, 2);
    const sent = posts('/autopilot/activate')[1].body;
    assert.equal(sent.passcode, PASS);
    assert.ok(typeof sent.confirmation === 'string' && sent.confirmation.length > 8, "the preview's confirmation is sent back");
    assert.equal(sent.include_waiting, true);

    // ── on-state readout ──
    await $('[data-ap-week]').waitFor();
    await page.waitForFunction(() => /This week: 0 of 3 posts/.test(document.querySelector('[data-ap-week]')?.textContent || ''));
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
    assert.equal(await entry('stuck').locator('[data-ap-mark="waits"]').textContent(), CEILING);
    if (!phone) await readable('.dc-days [data-ap-mark="waits"]');
    await shot(page, `autopilot-calendar_${tag}`);
    await calendar.locator('[data-home-filter="review"]').click();
    const cards = calendar.locator('[data-rq-card]');
    await page.waitForFunction(() => document.querySelectorAll('[data-rq-card]').length === 2 && document.querySelector('[data-rq-held]'));
    assert.deepEqual(await cards.evaluateAll((nodes) => nodes.map((n) => n.dataset.rqCard)), ['stuck-v', 'held-v'], 'covered posts are not in the queue');
    const stuck = calendar.locator('[data-rq-card="stuck-v"]');
    assert.equal(await stuck.locator('[data-rq-held]').textContent(), CEILING);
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
    assert.match(await $('[data-ap-off-reason]').innerText(), /A campaign limit was raised/);
    await backHome();
    const banner = calendar.locator('[data-ap-banner="camp-1"]');
    assert.match(await banner.innerText(), /Autopilot is off for In their own words\..*A campaign limit was raised/s);
    await readable('[data-ap-banner] > span');
    await shot(page, `autopilot-held_${tag}`);
    await banner.locator('[data-ap-open]').click();
    await block.waitFor();

    // ── paused wins in wording; Turn off is one confirm, no passcode ──
    srv.turnOn();
    camp.state = 'paused';
    await page.evaluate((next) => {
      const live = window.DeskV1Store.state().campaigns[0];
      Object.assign(live, { state: next.state, autopilot: next.autopilot });
    }, srv.v1());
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
    srv.agentCaller = true;   // the server's refusal of an agent changing a set budget
    await page.evaluate((id) => window.deskV1Nav('campaign', { campaignId: id, panel: 'limits' }), camp.id);
    await page.locator('[data-how-budget-btn="none"]').click();
    await page.getByText(BUDGET_403).first().waitFor();

    assert.deepEqual(errors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)), [], 'no page errors');
    console.log(`  ok ${tag}`);
  } finally {
    await t.context.close();
  }
}

for (const theme of ['warm', 'dark']) {
  await run({ width: 1440, height: 900 }, theme);
  await run({ width: 390, height: 844 }, theme);
}
console.log(`desk-v1-autopilot: PASS (1440 and 390, warm and dark; fake server only${shots ? `; ${shots} screenshots` : ''})`);
