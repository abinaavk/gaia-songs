// Generates README screenshots from the seeded (generated, placeholder) library:  npm run screenshots
import { test } from './fixtures.js';

test.skip(!process.env.SHOTS, 'set SHOTS=1 (npm run screenshots)');
const out = (n) => `screenshots/${n}.png`;

test('screenshots', async ({ page, loginAs }, ti) => {
  const phone = ti.project.name === 'phone';
  const sfx = phone ? '-phone' : '';
  await loginAs('admin@example.com');
  await page.goto('/');
  await page.waitForTimeout(1500);
  await page.screenshot({ path: out('home' + sfx) });
  if (!phone) {
    await page.goto('/library/albums').catch(() => {});
    await page.locator('a[href*="/album/"]').first().click().catch(() => {});
    await page.waitForTimeout(800);
    await page.locator('.main button.btn-play, .main .play-btn, .main [aria-label^="Play"]').first().click().catch(() => {});
    await page.waitForTimeout(1200);
    await page.screenshot({ path: out('player') });
    await page.getByRole('button', { name: /device/i }).first().click().catch(() => {});
    await page.waitForTimeout(600);
    await page.screenshot({ path: out('devices') });
    await page.keyboard.press('Escape');
    await page.goto('/admin');
    await page.waitForTimeout(1200);
    await page.screenshot({ path: out('admin') });
  }
  await page.goto('/settings');
  await page.getByTestId('settings-theme').getByText('Light', { exact: true }).click();
  await page.goto('/');
  await page.waitForTimeout(1000);
  await page.screenshot({ path: out('home-light' + sfx) });
});
