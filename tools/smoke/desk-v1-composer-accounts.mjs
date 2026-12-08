import assert from 'node:assert/strict';
import { eachViewport } from './_desk-c11.mjs';

await eachViewport(async ({ width, editor, pieces, headerNew, save, project, campaign, close, page }) => {
  await headerNew();
  await project('p0');
  assert.equal(await editor.locator('[data-composer-channel]').count(), 5);
  assert.equal(await editor.locator('[data-composer-channel][aria-pressed="true"]').count(), 0);
  await campaign('c0');
  assert.equal(await editor.locator('[data-composer-channel]').count(), 5);
  await editor.locator('[data-composer-channel="a0"]').click();
  await editor.locator('[data-composer-text]').fill('Workspace account outside campaign bounds.');
  await save();
  assert.equal(pieces[0].versions[0].channelId, 'a0');
  assert.equal(pieces[0].campaignId, 'c0');
  await close();
  await page.evaluate(() => window.deskV1Nav('composer', { campaignId: 'c0', familyId: 'legacy-new' }));
  assert.equal(await editor.locator('[data-composer-channel]').count(), 5);
  assert.equal(await editor.locator('[data-composer-channel="a1"]').getAttribute('aria-pressed'), 'true');
  console.log(`PASS C11 accounts ${width}: all five workspace accounts, per-post choice outside campaign bounds, campaign defaults`);
});
