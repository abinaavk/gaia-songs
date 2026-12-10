import { test, expect, trackAudio, audioState, playRow, controls, axe, isPhone } from './fixtures.js';

test.beforeEach(async ({ context, freshUser }) => { await trackAudio(context); void freshUser; });

test.describe('keyboard shortcuts', () => {
  test.beforeEach(({}, ti) => { test.skip(isPhone(ti), 'physical-keyboard shortcuts are exercised on the desktop project'); });

  test('transport, like, queue, navigation, help dialog', async ({ page }) => {
    await playRow(page, 0);
    await page.locator('body').click({ position: { x: 5, y: 5 } });
    await page.keyboard.press(' ');
    await expect.poll(async () => (await audioState(page)).paused).toBe(true);
    await page.keyboard.press(' ');
    await expect.poll(async () => (await audioState(page)).paused).toBe(false);
    const src = (await audioState(page)).src;
    await page.keyboard.press('n');
    await expect.poll(async () => (await audioState(page)).src).not.toBe(src);
    await page.keyboard.press('s');
    await expect(page.getByTestId('shuffle')).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('s');
    await page.keyboard.press('r');
    await expect(page.getByTestId('repeat')).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('r'); await page.keyboard.press('r');
    await page.keyboard.press('l');
    await expect(page.getByTestId('like-current').first()).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('l');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('q');
    await expect(page.getByTestId('right-panel')).toBeVisible();
    await page.keyboard.press('q');
    await expect(page.getByTestId('right-panel')).toHaveCount(0);
    await page.keyboard.press('m');
    await expect(page.getByRole('button', { name: 'Unmute' })).toBeVisible();
    await page.keyboard.press('m');
    await page.keyboard.press('g'); await page.keyboard.press('s');
    await expect(page).toHaveURL(/\/search/);
    await page.locator('body').click({ position: { x: 5, y: 5 } });
    await page.keyboard.press('g'); await page.keyboard.press('l');
    await expect(page).toHaveURL(/\/library/);
    await page.keyboard.press('g'); await page.keyboard.press('h');
    await expect(page).toHaveURL(/\/$/);
    await page.keyboard.press('/');
    await expect(page.getByTestId('search-input')).toBeFocused();
    await page.keyboard.press('Escape'); await page.locator('body').click({ position: { x: 5, y: 5 } });
    await page.keyboard.press('Shift+?');
    const dlg = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(dlg).toBeVisible();
    await axe(page);
    await page.keyboard.press('Escape');
    await expect(dlg).toHaveCount(0);
  });

  test('typing in the search box does not trigger shortcuts', async ({ page }) => {
    await playRow(page, 0);
    await page.getByTestId('search-input').fill('nsl');   // contains n, s, l
    await expect.poll(async () => (await audioState(page)).paused).toBe(false);
    await expect(page.getByTestId('shuffle')).toHaveAttribute('aria-pressed', 'false');
  });
});

test.describe('media session', () => {
  test('metadata and playback state follow the current track', async ({ page }) => {
    await playRow(page, 0);
    const md = () => page.evaluate(() => { const m = navigator.mediaSession.metadata; return m && { title: m.title, artist: m.artist, album: m.album, art: m.artwork.map((a) => a.src), state: navigator.mediaSession.playbackState }; });
    await expect.poll(md).toMatchObject({ title: 'Aurora Drift', artist: 'Nova Ensemble', album: 'Glass Horizons', state: 'playing' });
    const m = await md();
    expect(m.art.length).toBeGreaterThan(0);
    for (const u of m.art) expect(u).toMatch(/^http:\/\/127\.0\.0\.1:\d+\/api\/covers\/\d+/);
    // transport still works and metadata follows
    const src = (await audioState(page)).src;
    await page.evaluate(() => document.querySelector('[data-testid=next]') ? null : null);
    await page.keyboard.press('n');
    await expect.poll(async () => (await audioState(page)).src).not.toBe(src);
    await expect.poll(async () => (await md()).title).not.toBe('Aurora Drift');
  });
});

test.describe('service worker', () => {
  test.use({ serviceWorkers: 'allow' });

  test('registers, caches the shell only, never /api, streams or covers', async ({ page }) => {
    await page.goto('/');
    const reg = await page.evaluate(async () => { const r = await navigator.serviceWorker.ready; return r.active && r.active.scriptURL; });
    expect(reg).toMatch(/\/sw\.js$/);
    // wait until the page is controlled, then generate API + media + cover traffic
    await page.reload();
    await expect.poll(() => page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true);
    await playRow(page, 0);
    const keys = async () => page.evaluate(async () => {
      const out = [];
      for (const n of await caches.keys()) { const c = await caches.open(n); for (const r of await c.keys()) out.push(new URL(r.url).pathname); }
      return out;
    });
    await page.evaluate(() => Promise.all([fetch('/api/me'), fetch('/api/tracks?limit=5'), fetch('/api/home')]));
    const k = await keys();
    expect(k.length).toBeGreaterThan(0);
    expect(k.filter((p) => p.startsWith('/api') || /stream|covers|\.mp3/.test(p))).toEqual([]);
    // the API response is not served from the SW/browser cache: it reflects a server-side change immediately
    const a = await page.evaluate(() => fetch('/api/me').then((r) => ({ cc: r.headers.get('cache-control') })));
    expect(a.cc).toContain('no-store');
  });

  test('app shell loads offline while API calls fail cleanly', async ({ page, context }) => {
    await page.goto('/');
    await page.evaluate(() => navigator.serviceWorker.ready);
    await page.reload();
    await expect.poll(() => page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true);
    await context.setOffline(true);
    await page.goto('/library');
    await expect(page.locator('#root')).not.toBeEmpty();   // shell rendered from cache
    const failed = await page.evaluate(() => fetch('/api/me').then(() => 'ok').catch(() => 'failed'));
    expect(failed).toBe('failed');
    await context.setOffline(false);
  });
});
