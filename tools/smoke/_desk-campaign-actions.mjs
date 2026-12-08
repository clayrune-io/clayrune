export async function calendarHome(page, { tray = false } = {}) {
  await page.evaluate(() => window.deskV1JumpTo('home'));
  const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
  await home.waitFor();
  const sheet = home.locator('[data-home-tray-sheet]');
  if (tray && await sheet.isVisible() && await sheet.getAttribute('aria-expanded') === 'false') await sheet.click();
  return home;
}

export async function openCalendarKind(page, kind, campaignId = 'camp-1') {
  const home = await calendarHome(page);
  const closeTray = home.locator('[data-home-tray-close]');
  if (await closeTray.isVisible()) await closeTray.click();
  await home.locator('.dc-new-post').click();
  const menu = page.locator('[data-calendar-sheet="new-post"]');
  await menu.locator('[name="campaign"]').selectOption(campaignId);
  await menu.locator(`[data-new-kind="${kind}"]`).click();
}

export async function openHoldTime(page, day, campaignId = 'camp-1') {
  const home = await calendarHome(page);
  const closeTray = home.locator('[data-home-tray-close]');
  if (await closeTray.isVisible()) await closeTray.click();
  const pick = home.locator(`[data-home-day-pick="${day}"]`);
  if (await pick.isVisible()) await pick.click();
  await home.locator(`[data-home-new-post="${day}"]`).click();
  await page.locator('[data-hold-time]').click();
  const sheet = page.locator('[data-calendar-sheet="hold-time"]');
  await sheet.locator('[name="campaign"]').selectOption(campaignId);
  return sheet;
}

export async function openAskSuggestions(page, campaignId) {
  const home = await calendarHome(page);
  const closeTray = home.locator('[data-home-tray-close]');
  if (await closeTray.isVisible()) await closeTray.click();
  const filters = home.locator('[data-home-filters]');
  if (await filters.isVisible() && await filters.getAttribute('aria-expanded') === 'false') await filters.click();
  await home.locator('[data-home-ask-suggestions]').click();
  const sheet = page.locator('[data-calendar-sheet="ask-suggestions"]');
  await sheet.locator('[name="campaign"]').selectOption(campaignId);
  return sheet;
}

export async function calendarPieceCard(page, familyId) {
  const home = await calendarHome(page, { tray: true });
  const id = JSON.stringify(familyId);
  const undated = home.locator(`[data-home-tray-post=${id}]`);
  if (await undated.count()) return undated;
  await page.evaluate((key) => {
    const store = window.DeskV1Store.state();
    const family = store.families.find((item) => item.id === key);
    const time = family.versions.map(window.deskV1CalendarVersionWhen).find(Boolean);
    const day = window.DeskV1CalendarDates.dayKey(time);
    window.deskV1Nav('home', {
      calendarHome: {
        anchor: new Date(day + 'T12:00:00'), selectedDay: day, view: 'week', filter: 'all',
        excludedAccounts: new Set(), excludedCampaigns: new Set(),
      },
    });
  }, familyId);
  return home.locator(`[data-home-post=${id}]`).first();
}

export async function openCalendarPiece(page, familyId) {
  const card = await calendarPieceCard(page, familyId);
  await card.locator('[data-home-tray-edit], [data-chip-version]').click();
}

export async function openCampaignComposer(page) {
  await page.evaluate(() => {
    const campaign = window.DeskV1Store.state().campaigns.find((item) =>
      item.id === document.querySelector('[data-campaign-drawer]')?.dataset.campaignDrawer);
    window.DeskV1Composer.open(campaign);
  });
  await page.locator('[data-composer]').waitFor();
}
