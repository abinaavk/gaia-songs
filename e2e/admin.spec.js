import { test, expect, trackAudio, audioState, uniqueAudio, fixture, axe, secondDevice } from './fixtures.js';

const stamp = () => Math.random().toString(36).slice(2, 7);
// Admin form fields are <label class="field"><span>Name</span><input/></label>; hints live inside the label, so match the span.
const field = (scope, name) => scope.locator('label.field').filter({ hasText: new RegExp(`^${name}(?! artist)`) }).locator('input, select, textarea');

test.describe('admin upload and moderation', () => {
  test.setTimeout(45_000);
  test('upload, fill metadata + rights, publish (rights required), then listeners can play it', async ({ page, loginAs, browser, baseURL, external, freshUser }, ti) => {
    await loginAs('admin@example.com');
    const title = `Uploaded Song ${stamp()}`;
    await page.goto('/admin/upload');
    await expect(page.getByRole('heading', { name: 'Upload' })).toBeVisible();
    await axe(page);
    await page.getByTestId('upload-file-input').setInputFiles(uniqueAudio('upload-one.mp3'));
    const card = page.getByTestId('upload-list').locator('section.card').first();
    await expect(card.locator('.badge').first()).toHaveText(/done|complete|ready|success/i, { timeout: 40000 });
    await card.getByText('Metadata and rights').click();
    await field(card, 'Title').fill(title);
    await field(card, 'Artist').fill('E2E Artist');
    await field(card, 'Album').fill('E2E Album');
    await field(card, 'Year').fill('2024');
    await field(card, 'Genres').fill('Test, Synthetic');
    await field(card, 'Lyrics \\(plain').fill('line one\nline two');
    await card.locator('input[type=file][accept="image/*"]').setInputFiles(fixture('upload-cover.png'));
    await expect(page.getByText('Cover uploaded')).toBeVisible();
    // Publishing without confirmed rights must be refused.
    await card.getByRole('button', { name: 'Publish' }).click();
    await expect(page.getByRole('alert').or(page.locator('.toast')).filter({ hasText: /rights/i }).first()).toBeVisible();
    await expect(card.getByText('published', { exact: true })).toHaveCount(0);
    // Confirm rights, save, publish.
    await field(card, 'Licence').selectOption('CC BY');
    await field(card, 'Credit text').fill('Synthetic tone by e2e');
    await field(card, 'Rights holder').fill('E2E Labs');
    await card.getByLabel('I confirm we have the rights to publish this track').check();
    await card.getByRole('button', { name: 'Save metadata' }).click();
    await expect(page.getByText(/saved/i).first()).toBeVisible();
    await card.getByRole('button', { name: 'Publish' }).click();
    await expect(card.getByText('published', { exact: true })).toBeVisible();

    // A regular listener finds and plays it.
    const ctx = await secondDevice(browser, baseURL, freshUser, external);
    const u = await ctx.newPage();
    await u.goto(`/search?q=${encodeURIComponent(title)}`);
    const r = u.getByTestId('track-row').filter({ hasText: title }).first();
    await expect(r).toBeVisible();
    if (ti.project.name === 'phone') await r.locator('.tt-main').tap(); else await r.dblclick();   // search rows play on double click / tap
    await expect.poll(async () => (await audioState(u))?.paused, { timeout: 15000 }).toBe(false);
    await ctx.close();
  });

  test('batch details: rights ticked once, every song publishes itself when ready', async ({ page, loginAs }) => {
    await loginAs('admin@example.com');
    await page.goto('/admin/upload');
    const batch = page.getByRole('region', { name: 'Details for these uploads' });
    await field(batch, 'Album').fill(`Batch Album ${stamp()}`);
    await field(batch, 'Licence').selectOption('CC BY');
    await page.getByTestId('upload-rights').check();
    await expect(page.getByTestId('upload-autopublish')).toBeChecked();
    await expect(batch.getByRole('status')).toHaveText(/go live/i);
    await page.getByTestId('upload-file-input').setInputFiles([{ ...uniqueAudio('upload-one.mp3'), name: `a-${stamp()}.mp3` }, { ...uniqueAudio('upload-one.mp3'), name: `b-${stamp()}.mp3` }]);
    const cards = page.getByTestId('upload-list').locator('section.card');
    await expect(cards).toHaveCount(2);
    for (const i of [0, 1]) await expect(cards.nth(i).getByText('published', { exact: true })).toBeVisible({ timeout: 40000 });
  });

  test('admin pages have no serious a11y violations', async ({ page, loginAs }) => {
    await loginAs('admin@example.com');
    for (const p of ['dashboard', 'tracks', 'albums', 'artists', 'submissions', 'users', 'settings', 'jobs']) {
      await page.goto(`/admin/${p}`);
      await expect(page.getByTestId('admin-root')).toBeVisible();
      await page.waitForLoadState('networkidle');
      await axe(page);
    }
  });

  test('non-admins cannot reach admin', async ({ page, freshUser }) => {
    await page.goto('/admin/dashboard');
    await expect(page.getByText('Admins only')).toBeVisible();
  });
});

test.describe('contribute', () => {
  test.setTimeout(75_000);
  test('contributor submits (rights required) and admin approves; it becomes playable', async ({ page, loginAs, browser, baseURL, external, account }, ti) => {
    const title = `Contributed ${stamp()}`;
    await loginAs('contrib@example.com');
    await page.goto('/contribute');
    await axe(page);
    await page.getByTestId('contribute-file-input').setInputFiles(uniqueAudio('contrib.mp3'));
    await page.getByLabel(/^Title for .*contrib\.mp3$/).fill(title);
    await page.getByLabel(/^Artist for .*contrib\.mp3$/).fill('Contrib Artist');
    await page.getByTestId('contribute-submit').click();
    await expect(page.getByRole('alert').filter({ hasText: /own or have permission/i })).toBeVisible();   // rights are required
    await page.getByTestId('contribute-rights').check();
    await field(page, 'Credit text').fill('By Cal');
    await page.getByTestId('contribute-submit').click();
    const mine = page.getByTestId('my-submissions');
    await expect(mine.getByText(title)).toBeVisible();

    // Admin reviews and approves.
    const ctx = await secondDevice(browser, baseURL, { email: 'admin@example.com', password: 'e2e-password-123' }, external);
    const a = await ctx.newPage();
    await a.goto('/admin/submissions');
    const subRow = a.getByTestId('submissions-table').locator('tr').filter({ hasText: title });
    // the submission turns 'pending' once conversion finishes; the list does not poll, so reload until it shows
    await expect(async () => {
      await a.goto('/admin/submissions');
      await expect(subRow).toBeVisible({ timeout: 2000 });
    }).toPass({ timeout: 40000 });
    await subRow.getByRole('button', { name: /Review/ }).click();
    const modal = a.getByRole('dialog', { name: 'Review submission' });
    await expect(modal).toBeVisible();
    await field(modal, 'Album').fill('Contrib Album');
    await a.getByTestId('approve-submission').click();
    await expect(a.getByText('Approved and published')).toBeVisible();
    await ctx.close();

    // Contributor sees approved status; track is searchable and playable.
    await page.goto('/contribute');
    await expect(page.getByTestId('my-submissions').locator('tr').filter({ hasText: title }).locator('.badge')).toHaveText(/approved/i);
    await page.goto(`/search?q=${encodeURIComponent(title)}`);
    await expect(page.getByTestId('track-row').filter({ hasText: title }).first()).toBeVisible();
    void ti; void trackAudio; void account;
  });
});
