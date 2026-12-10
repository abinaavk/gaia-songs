import { test, expect, trackAudio, audioState, playRow, controls, axe, isPhone } from './fixtures.js';

test.beforeEach(async ({ context, loginAs, freshUser }) => { await trackAudio(context); void freshUser; });

test.describe('playback', () => {
  test('play, pause, next, previous, seek, shuffle, repeat, volume', async ({ page }, testInfo) => {
    await playRow(page, 0);
    const c = await controls(page, testInfo);
    await expect(c.getByRole('button', { name: 'Pause' }).first()).toBeVisible();
    // position advances
    const t0 = (await audioState(page)).t;
    await expect.poll(async () => (await audioState(page)).t, { timeout: 8000 }).toBeGreaterThan(t0 + 0.8);
    // pause / resume
    await c.getByTestId('play-pause').click();
    await expect.poll(async () => (await audioState(page)).paused).toBe(true);
    await c.getByTestId('play-pause').click();
    await expect.poll(async () => (await audioState(page)).paused).toBe(false);
    // next changes the track, previous (within 3s) goes back
    const title1 = await page.evaluate(() => document.title);
    const src1 = (await audioState(page)).src;
    await c.getByTestId('next').click();
    await expect.poll(async () => (await audioState(page))?.src).not.toBe(src1);
    await c.getByTestId('prev').click();   // restarts or goes back; either way playback continues
    await expect.poll(async () => (await audioState(page))?.paused).toBe(false);
    // seek with keyboard on the slider
    const seek = c.getByTestId('seek');
    await seek.focus();
    await seek.press('End');
    await expect.poll(async () => (await audioState(page)).t, { timeout: 8000 }).toBeGreaterThan(20);
    // shuffle + repeat toggles
    const shuffle = c.getByTestId('shuffle');
    await shuffle.click();
    await expect(shuffle).toHaveAttribute('aria-pressed', 'true');
    await shuffle.click();
    await expect(shuffle).toHaveAttribute('aria-pressed', 'false');
    const rep = c.getByTestId('repeat');
    await rep.click();
    await expect(rep).toHaveAttribute('aria-pressed', 'true');
    await rep.click(); await rep.click();
    await expect(rep).toHaveAttribute('aria-pressed', 'false');
    // volume
    const vol = c.getByTestId('volume');
    await vol.fill('20');
    await expect.poll(async () => (await audioState(page)).vol).toBeCloseTo(0.2, 1);
    void title1;
  });

  test('now playing view has no serious a11y issues', async ({ page }, testInfo) => {
    await playRow(page, 0);
    await controls(page, testInfo);
    if (!isPhone(testInfo)) { await page.getByRole('button', { name: 'Now playing view' }).click(); await expect(page.getByTestId('now-playing')).toBeVisible(); }
    await axe(page);
  });
});
