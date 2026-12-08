// "+ New campaign" now opens a sheet. These are the two ways a smoke gets a
// fresh draft campaign: through the sheet, or as a record an older Desk left
// (the only way a campaign can still be without a project).

// Call after pressing a "+ New campaign" button. Resolves the new campaign's id.
export async function createFromSheet(page, { name = 'Smoke campaign', project } = {}) {
  const sheet = page.locator('[data-campaign-sheet]');
  await sheet.locator('[data-cs-name]').fill(name);
  if (project) await sheet.locator('[data-cs-project]').selectOption(project);
  await sheet.locator('[data-cs-create]').click();
  await sheet.waitFor({ state: 'detached', timeout: 8000 }).catch(async (error) => {
    console.error(`The sheet is still open and says: "${await sheet.locator('[data-cs-error]').textContent()}"`);
    throw error;
  });
  return page.evaluate(() => window.DeskV1Store.state().campaigns.at(-1).id);
}

// Demo mode: put a draft straight into the fixtures and repaint.
export function seedDraft(page, { name = 'New campaign', projectId = null } = {}) {
  return page.evaluate((options) => {
    const camp = window.DeskV1CampaignSheet.record(options);
    window.DeskV1Fixtures.campaigns.push(camp);
    window.deskV1Render();
    return camp.id;
  }, { name, projectId });
}
