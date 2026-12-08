import assert from 'node:assert/strict';
import { eachViewport } from './_desk-c11.mjs';

await eachViewport(async ({ width, editor, pieces, writes, headerNew, save, project, campaign, close, page, home }) => {
  await headerNew();
  await project('p0');
  await editor.locator('[data-composer-text]').fill('Label this saved post.');
  await save();
  await close();
  if (width === 390) await home.locator('[data-home-tray-sheet]').click();
  await home.locator(`[data-home-tray-edit="${pieces[0].id}"]`).click();
  await editor.locator('[data-composer-campaign]').click();
  assert.equal(await editor.locator('[data-composer-campaign-choice="c1"]').count(), 0);
  assert.equal(await editor.locator('[data-composer-campaign-choice="c0"] .desk-v1-composer-swatch').count(), 1);
  assert.equal(await editor.getByText('New label', { exact: true }).count(), 0);
  await editor.locator('[data-composer-campaign-choice="c0"]').click();
  await save();
  assert.equal(pieces[0].campaignId, 'c0');
  await campaign('');
  await save();
  assert.equal(pieces[0].campaignId, null);
  assert.deepEqual(writes.filter((w) => w.method === 'PATCH' && 'campaign_id' in w.body).map((w) => w.body.campaign_id), ['c0', null]);
  await close();
  await page.evaluate(() => window.deskV1Nav('composer', { campaignId: 'c0', familyId: 'legacy-new' }));
  assert.match(await editor.locator('[data-composer-campaign]').textContent(), /In their own words/);
  console.log(`PASS C11 campaign ${width}: same-project coloured labels, assign/remove PATCH, campaign preselection`);
});
