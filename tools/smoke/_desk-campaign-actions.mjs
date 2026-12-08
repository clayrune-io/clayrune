export async function calendarHome(page, { tray = false } = {}) {
  await page.evaluate(() => window.deskV1JumpTo('home'));
  const home = page.locator('#desk-v1-body > .desk-v1-calendar-home');
  await home.waitFor();
  const sheet = home.locator('[data-home-tray-sheet]');
  if (tray && await sheet.isVisible() && await sheet.getAttribute('aria-expanded') === 'false') await sheet.click();
  return home;
}

export async function openIntake(page) {
  const add = page.locator('[data-what-tray]');
  if (!(await add.evaluate((item) => item.open))) await add.locator('summary').click();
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
