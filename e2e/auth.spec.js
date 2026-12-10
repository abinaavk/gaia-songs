import { test, expect, PASSWORD, axe } from './fixtures.js';

test.describe('authentication', () => {
  test('unauthenticated visit redirects to login; a11y', async ({ page }) => {
    await page.goto('/library');
    await expect(page).toHaveURL(/\/login/);
    await expect(page.getByRole('heading', { name: /Log in to Gaia Songs/ })).toBeVisible();
    await axe(page);
  });

  test('email login with wrong then right password', async ({ page }) => {
    await page.goto('/login');
    await page.getByLabel('Email').fill('user@example.com');
    await page.getByLabel('Password').fill('wrong-password-x');
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page.getByTestId('auth-error')).toBeVisible();
    await page.getByLabel('Password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId('account-menu')).toBeVisible();
    await page.reload();
    await expect(page.getByTestId('account-menu')).toBeVisible();   // session persists
  });

  test('register a new account, log out, log back in', async ({ page, account }) => {
    await page.goto('/register');
    await page.getByLabel('Display name').fill(account.name);
    await page.getByLabel('Email').fill(account.email);
    await page.getByLabel('Password').fill(account.password);
    await page.getByRole('button', { name: 'Sign up' }).click();
    await expect(page.getByTestId('account-menu')).toBeVisible();
    await page.getByTestId('account-menu').click();
    await page.getByRole('menuitem', { name: 'Log out' }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.getByLabel('Email').fill(account.email);
    await page.getByLabel('Password').fill(account.password);
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page.getByTestId('account-menu')).toBeVisible();
  });

  test('mocked Google login creates an account and signs in', async ({ page, context }) => {
    // The Google consent screen is stubbed: the real /start call is made (server stores state+nonce), then the
    // browser is sent straight back to our callback as if the user had approved.
    await context.route('**/api/auth/google/start*', async (route) => {
      const upstream = await route.fetch({ maxRedirects: 0 });
      const loc = new URL(upstream.headers().location);
      expect(loc.origin).toBe('https://accounts.google.com');
      const cb = `${loc.searchParams.get('redirect_uri')}?code=fake-code&state=${encodeURIComponent(loc.searchParams.get('state'))}`;
      await route.fulfill({ status: 302, headers: { location: cb } });
    });
    await page.goto('/login');
    await expect(page.getByTestId('google-btn')).toBeVisible();
    await page.getByTestId('google-btn').click();
    await expect(page.getByTestId('account-menu')).toBeVisible();
    await page.getByTestId('account-menu').click();
    await page.getByRole('menuitem', { name: 'Account' }).click();
    await expect(page.getByText('gina@example.com').first()).toBeVisible();
  });
});
