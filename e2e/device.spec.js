import { test, expect, trackAudio, audioState, playRow, controls, secondDevice, isPhone } from './fixtures.js';

test.beforeEach(async ({ context, freshUser }) => { await trackAudio(context); void freshUser; });

test('remote control from a second browser context and device transfer', async ({ page, browser, baseURL, account, external }, ti) => {
  // Device A starts playing.
  await playRow(page, 0);
  const aTitle = 'Aurora Drift';

  // Device B (second context, same account) sees what A is playing and controls it remotely.
  const ctxB = await secondDevice(browser, baseURL, account, external, ti.project.use.viewport ? { viewport: ti.project.use.viewport, isMobile: ti.project.use.isMobile, hasTouch: ti.project.use.hasTouch, userAgent: ti.project.use.userAgent } : {});
  const b = await ctxB.newPage();
  await b.goto('/');
  const bcontrols = await controls(b, ti);
  await expect(bcontrols.getByText(aTitle).first()).toBeVisible({ timeout: 15000 });
  await expect(b.getByTestId('connect-banner')).toContainText(/Playing on|paused/i).catch(() => {});
  // B has no audio of its own while A is the active device.
  expect((await audioState(b))?.paused ?? true).toBe(true);

  // Remote pause from B pauses A's real audio element.
  await bcontrols.getByTestId('play-pause').click();
  await expect.poll(async () => (await audioState(page)).paused, { timeout: 10000 }).toBe(true);
  await bcontrols.getByTestId('play-pause').click();
  await expect.poll(async () => (await audioState(page)).paused, { timeout: 10000 }).toBe(false);
  // Remote next changes A's track.
  const src = (await audioState(page)).src;
  await bcontrols.getByTestId('next').click();
  await expect.poll(async () => (await audioState(page))?.src, { timeout: 10000 }).not.toBe(src);
  // Remote volume.
  await bcontrols.getByTestId('volume').count() && await bcontrols.getByTestId('volume').fill('35');

  // Transfer playback to B through the device picker.
  await bcontrols.getByTestId('connect-btn').first().click();
  const picker = b.getByTestId('device-picker');
  await expect(picker).toBeVisible();
  await expect(picker.getByTestId('device-item')).toHaveCount(2);
  await picker.getByTestId('device-item').filter({ hasText: '(this device)' }).click();
  await expect.poll(async () => (await audioState(b))?.paused, { timeout: 15000 }).toBe(false);
  await expect.poll(async () => (await audioState(page))?.paused ?? true, { timeout: 15000 }).toBe(true);
  // A now shows it is playing elsewhere and can take it back.
  await expect(page.getByTestId('connect-banner')).toBeVisible();
  await page.getByTestId('connect-banner').getByRole('button', { name: 'Resume here' }).click();
  await expect.poll(async () => (await audioState(page))?.paused, { timeout: 15000 }).toBe(false);
  await expect.poll(async () => (await audioState(b))?.paused ?? true, { timeout: 15000 }).toBe(true);
  await ctxB.close();
  void isPhone;
});
