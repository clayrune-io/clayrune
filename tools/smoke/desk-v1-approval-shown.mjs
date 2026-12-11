#!/usr/bin/env node
// Nothing is approved that was not on screen. Every approve call a page makes is
// compared with what its DOM showed for that post when the person pressed the
// button: the whole text, and every attached picture and video drawn. Live mode
// against a fake server; nothing here reaches a real workspace.
import assert from 'node:assert/strict';
import { desk, drawn, LONG, passcode } from './_desk-approval-harness.mjs';

const card = (page, id) => page.locator(`[data-rq-card="${id}-v"]`);
const sheet = (page) => page.locator('.desk-v1-rules-sheet');
// For a check that must reach its assertion on a page with no thumbnails at all.
const settle = (page, selector) => drawn(page, selector).catch(() => {});
// The text a person could read: the element's own, and none of it clamped away.
const onScreen = (locator) => locator.evaluate((el) => (el.scrollHeight <= el.clientHeight + 1 ? el.textContent : ''));
const rowsShown = async (page) => {
  const out = new Map();
  for (const row of await sheet(page).locator('[data-rq-confirm]').all()) {
    out.set(await row.getAttribute('data-rq-confirm'), await row.evaluate((el) => {
      const text = el.querySelector('[data-rq-confirm-text]');
      return text ? text.textContent : el.textContent;
    }));
  }
  return out;
};
function nothingUnseen(fake, shown) {
  for (const [versionId, digest] of fake.approved) {
    const text = fake.texts.get(digest);
    assert.ok((shown.get(versionId) || '').includes(text),
      `approved text of ${versionId} that the page never showed: ${JSON.stringify(text)} / shown ${JSON.stringify(shown.get(versionId))}`);
  }
}

const SCENARIOS = {
  async 'a line rewritten after the cards were read is not approved by Approve all'(page, fake) {
    await settle(page, '[data-rq]');
    fake.rewrite('one', 'First line, which stays.\nSecond line, rewritten behind the page.');
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await settle(page, '.desk-v1-rules-sheet');
    const shown = await rowsShown(page);
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="one-v"]').waitFor();
    nothingUnseen(fake, shown);
    assert.ok(!fake.approved.some(([id]) => id === 'one-v'));
    assert.match(await card(page, 'one').locator('[data-rq-text]').textContent(), /rewritten behind the page/);
  },

  async 'Approve all lists every post whole, with account, time, campaign and its files drawn'(page, fake) {
    await drawn(page, '[data-rq]');
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await drawn(page, '.desk-v1-rules-sheet');
    for (const [id, name] of [['one', 'chart.png'], ['film', 'clip.webm']]) {
      const row = sheet(page).locator(`[data-rq-confirm="${id}-v"]`);
      assert.equal(await row.locator('[data-am-name]').textContent(), name);
      assert.match(await row.textContent(), /In their own words/);
      assert.match(await row.textContent(), /Dec \d+.*10:00/);
    }
    assert.equal(await sheet(page).locator('[data-rq-confirm="film-v"] video').count(), 1);
    assert.equal(await onScreen(sheet(page).locator('[data-rq-confirm="long-v"] [data-rq-confirm-text]')), LONG);
    const shown = await rowsShown(page);
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="long-v"]').waitFor();
    assert.equal(fake.approved.length, 3);
    nothingUnseen(fake, shown);
  },

  async 'a card approves only once it shows its whole text'(page, fake) {
    const long = card(page, 'long');
    assert.ok(await long.locator('[data-rq-approve]').isDisabled(), 'a clamped card cannot be approved');
    assert.equal(await card(page, 'one').locator('[data-rq-cut]').isVisible(), false);
    await long.locator('[data-rq-expand]').click();
    assert.equal(await onScreen(long.locator('[data-rq-text]')), LONG);
    const shown = new Map([['long-v', await onScreen(long.locator('[data-rq-text]'))]]);
    await long.locator('[data-rq-approve]').click();
    await passcode(page);
    await long.waitFor({ state: 'detached' });
    assert.equal(fake.approved.length, 1);
    nothingUnseen(fake, shown);
  },

  async 'a picture that did not load is not approved'(page, fake) {
    fake.broken.add('chart.png');
    await page.evaluate(() => window.deskV1Render());
    await card(page, 'one').locator('img').waitFor();
    await card(page, 'one').locator('[data-rq-approve]').click();
    await page.getByText('“chart.png” has not shown here').first().waitFor();
    assert.equal(await page.locator('[id^="hp-passcode-"]').count(), 0);
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await drawn(page, '.desk-v1-rules-sheet [data-rq-confirm="film-v"]');
    await sheet(page).locator('[data-confirm-accept]').click();
    await passcode(page);
    await page.locator('[data-rq-result="one-v"]').waitFor();
    assert.match(await page.locator('[data-rq-result="one-v"]').textContent(), /Not approved\. “chart\.png” has not shown here/);
    assert.deepEqual(fake.approved.map(([id]) => id).sort(), ['film-v', 'long-v']);
  },

  async 'an open confirm closes when the posts are painted again with a change'(page, fake) {
    await page.locator('[data-rq-all]').click();
    await sheet(page).waitFor();
    await page.evaluate(() => {
      const family = window.DeskV1Store.state().families.find((row) => row.id === 'one');
      Object.assign(family, { body: 'A newer text.' });
      family.versions[0].approvalDigest = 'd:newer';
      window.deskV1Render();
    });
    await sheet(page).waitFor({ state: 'detached' });
    await page.getByText('This post changed, read it again.').first().waitFor();
    assert.deepEqual(fake.approved, []);
  },

  async 'a file swapped before the person attaches another is not approved unseen'(page, fake) {
    await page.evaluate(() => window.deskV1Nav('review', { campaignId: 'camp-1', versionId: 'one-v' }));
    const primary = page.locator('[data-act-primary]');
    await primary.waitFor();
    // Someone else replaces the picture's bytes, then the person adds a second file.
    Object.assign(fake.find('one').assets[0], { sha: 1 });
    fake.stamp(fake.find('one'));
    await page.evaluate(async () => {
      const family = window.DeskV1Store.state().families.find((row) => row.id === 'one');
      family.assets.push({ id: 'a2', kind: 'image', title: 'second.png', src: '/api/serve-image?path=second.png' });
      await window.DeskV1Store.api('POST', '/api/desk/pieces/one/assets', { id: 'a2', title: 'second.png' });
      await new Promise((done) => setTimeout(done, 20));
    });
    await primary.click();
    const asked = page.locator('[id^="hp-passcode-"]');
    const refused = page.getByText(/Not approved:/).first();
    await asked.or(refused).first().waitFor();
    if (await asked.count()) await passcode(page);
    await page.waitForTimeout(200);
    assert.deepEqual(fake.approved, [], 'a digest for a file the page never drew was approved');
    assert.match(await refused.textContent(), /This post changed, read it again\./);
    // The screen now draws what is stored, and that can be approved.
    await drawn(page, '.desk-v1-review');
    assert.deepEqual(await page.locator('.desk-v1-review [data-am-name]').allTextContents(), ['chart.png', 'second.png']);
    assert.ok(fake.loads.some((load) => load.startsWith('chart.png?a1.1')), `the new bytes were asked for: ${fake.loads}`);
    await primary.click();
    await passcode(page);
    // Approving moves the screen on and says so in a toast (desk-v1-review-advance.js).
    await page.locator('.toast', { hasText: /Approved: / }).first().waitFor();
    assert.equal(fake.approved.length, 1);
  },
};

let failed = 0;
const only = process.argv[2];
for (const theme of ['warm', 'dark']) {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    for (const [name, work] of Object.entries(SCENARIOS)) {
      if (only && !name.includes(only)) continue;
      try {
        await desk(viewport, theme, work);
        console.log(`PASS ${viewport.width} ${theme} ${name}`);
      } catch (error) {
        failed += 1;
        console.log(`FAIL ${viewport.width} ${theme} ${name}: ${String(error.message).split('\n')[0]}`);
      }
    }
  }
}
process.exit(failed ? 1 : 0);
