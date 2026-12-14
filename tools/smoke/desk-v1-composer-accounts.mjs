import assert from 'node:assert/strict';
import { day, eachViewport } from './_desk-c11.mjs';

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

await eachViewport(async ({ width, home, editor, pieces, writes, close, page }) => {
  const post = pieces[0];
  if (width === 390) await home.locator(`[data-home-day-pick="${day}"]`).click();
  await home.locator(`[data-home-day="${day}"] [data-home-post="${post.id}"] [data-chip-version]`).first().click();
  const blog = editor.locator('[data-composer-channel="a2"]');
  const review = page.locator('#desk-v1-body');
  await editor.locator('[data-composer-open-review]').click();
  await review.getByRole('button', { name: 'Publish now by hand' }).waitFor();
  await page.locator('.desk-v1-back').click();

  const blogWrite = '**/api/desk/pieces/blog-draft/versions/blog-version';
  await page.route(blogWrite, route => route.fulfill({ status: 409, json: { error: 'injected refusal' } }));
  await blog.click();
  await editor.getByText('Destination was not removed: injected refusal', { exact: true }).waitFor();
  assert.equal(await blog.getAttribute('aria-pressed'), 'true');
  assert.equal(post.versions[0].state, 'needs_review');
  await page.unroute(blogWrite);
  await Promise.all([
    page.waitForResponse(response => response.request().method() === 'PATCH'
      && response.url().endsWith('/versions/blog-version') && response.ok()),
    blog.click(),
  ]);
  await editor.getByText('Destination removed', { exact: true }).waitFor();
  await close();
  assert.equal(post.versions[0].state, 'archived');
  assert.equal(post.versions[1].state, 'needs_review');
  assert.deepEqual(writes.map(write => write.body), [{ state: 'archived' }]);
  await page.evaluate(() => window.deskV1Nav('review', { campaignId: null, versionId: 'blog-version' }));
  await review.getByRole('button', { name: 'Publish now…' }).waitFor();
  assert.doesNotMatch(await review.innerText(), /Blog · Clayrune|You publish this one|Publish now by hand/);
  console.log(`PASS calendar destination removal ${width}: the archived blog copy leaves Review`);
}, { seed({ accounts, pieces }) {
  accounts[1].capability = 'direct';
  pieces.push({ id: 'blog-draft', projectId: 'p0', campaignId: null, kind: 'post',
    title: 'An article', body: 'A draft with two destinations.', assets: [], versions: [
      { id: 'blog-version', channelId: 'a2', state: 'needs_review', publishAt: `${day}T20:00:00Z` },
      { id: 'company-version', channelId: 'a1', state: 'needs_review', publishAt: `${day}T20:00:00Z` },
    ] });
} });
