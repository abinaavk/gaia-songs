import { test as base, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import fs from 'node:fs';
import path from 'node:path';

export const PASSWORD = 'e2e-password-123';
export const FIXTURES = '/tmp/gaia-e2e-run/fixtures';
export const fixture = (name) => path.join(FIXTURES, name);

const isLocal = (u) => /^(https?|ws):\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$)/.test(u) || /^(data|blob|about):/.test(u);

// Every context blocks all non-localhost traffic and records attempts; a test fails if any occurred.
async function guard(context, bag) {
  await context.route((url) => !isLocal(url.href), (route) => {
    bag.push(route.request().url());
    return route.abort('blockedbyclient');
  });
}

export const test = base.extend({
  external: [async ({}, use) => { await use([]); }, { auto: true }],
  context: async ({ context, external }, use) => {
    await guard(context, external);
    await use(context);
    expect(external, 'external network requests').toEqual([]);
  },
  // a fresh account registered through the API (registration is open on the e2e server)
  account: async ({ browser }, use, testInfo) => {
    const email = `u${Date.now()}${Math.random().toString(36).slice(2, 7)}@example.com`;
    await use({ email, password: PASSWORD, name: 'Test ' + testInfo.project.name });
  },
  /** sign in an existing seeded account through the API, return page */
  loginAs: async ({ context, page, baseURL }, use) => {
    await use(async (email, password = PASSWORD) => {
      const r = await context.request.post(`${baseURL}/api/auth/login`, { data: { email, password }, headers: { 'X-Request': 'GaiaSongs' } });
      expect(r.ok(), await r.text()).toBeTruthy();
      return page;
    });
  },
  /** register a fresh user via API and log in (isolated state for likes/playlists/devices) */
  freshUser: async ({ context, baseURL, account }, use) => {
    const r = await context.request.post(`${baseURL}/api/auth/register`, { data: { email: account.email, password: account.password, display_name: account.name }, headers: { 'X-Request': 'GaiaSongs' } });
    expect(r.ok(), await r.text()).toBeTruthy();
    await use(account);
  },
});

export { expect };

export async function axe(page, opts = {}) {
  const b = new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']);
  if (opts.exclude) opts.exclude.forEach((s) => b.exclude(s));
  const r = await b.analyze();
  const bad = r.violations.filter((v) => ['serious', 'critical'].includes(v.impact));
  expect(bad.map((v) => `${v.id} (${v.impact}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`), 'axe violations').toEqual([]);
}

/** Unique copy of a fixture so content-hash dedupe never collides across projects/runs. */
export function uniqueAudio(name) {
  const buf = fs.readFileSync(fixture(name));
  return { name: `${Date.now()}-${name}`, mimeType: 'audio/mpeg', buffer: Buffer.concat([buf, Buffer.alloc(32, Math.floor(Math.random() * 250))]) };
}

export const isPhone = (testInfo) => testInfo.project.name === 'phone';

/** Records every `new Audio()` so tests can inspect real playback (the engine keeps them detached). */
export async function trackAudio(context) {
  await context.addInitScript(() => {
    const Orig = window.Audio;
    window.__audios = [];
    window.Audio = function (...a) { const el = new Orig(...a); window.__audios.push(el); return el; };
    window.Audio.prototype = Orig.prototype;
  });
}
export const audioState = (page) => page.evaluate(() => {
  const a = (window.__audios || []).find((e) => e.src && !e.paused) || (window.__audios || []).find((e) => e.src) || null;
  return a ? { src: a.src, paused: a.paused, t: a.currentTime, vol: a.volume, muted: a.muted, ready: a.readyState } : null;
});

/** Start playing the n-th row of Library > Songs. */
export async function playRow(page, n = 0) {
  await page.goto('/library?tab=songs');
  const row = page.getByTestId('track-row').nth(n);
  await expect(row).toBeVisible();
  if (await page.evaluate(() => matchMedia('(hover: none)').matches)) await row.locator('.tt-main').tap();   // touch: tapping a row plays it
  else { await row.hover(); await row.getByRole('button', { name: /^Play / }).click(); }
  await expect(page.getByTestId('player-bar')).toBeVisible();
  await expect.poll(async () => (await audioState(page))?.paused, { timeout: 15000 }).toBe(false);
}

/** The element that holds the full transport controls: the player bar (desktop) or the now-playing sheet (phone). */
export async function controls(page, testInfo) {
  if (isPhone(testInfo)) {
    if (!(await page.getByTestId('now-playing').isVisible())) await page.getByRole('button', { name: /Open now playing/ }).first().click();
    return page.getByTestId('now-playing');
  }
  return page.getByTestId('player-bar');
}

/** A second, isolated browser context signed in as the same account (a second "device"), with the same network guard. */
export async function secondDevice(browser, baseURL, account, external, projectUse = {}) {
  const ctx = await browser.newContext({ baseURL, ...projectUse });
  await guard(ctx, external);
  await trackAudio(ctx);
  const r = await ctx.request.post(`${baseURL}/api/auth/login`, { data: { email: account.email, password: account.password }, headers: { 'X-Request': 'GaiaSongs' } });
  expect(r.ok()).toBeTruthy();
  return ctx;
}
