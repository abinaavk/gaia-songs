import fs from 'node:fs';
import { defineConfig, devices } from '@playwright/test';

const PORT = Number(process.env.E2E_PORT || 8791);
const BASE = `http://127.0.0.1:${PORT}`;
const PY = process.env.E2E_PYTHON || '.venv/bin/python';
// Sandboxes without system browser libraries can point E2E_LIBS at an extracted lib dir (colon separated).
const libs = process.env.E2E_LIBS || ['/tmp/syslibs/usr/lib/x86_64-linux-gnu', '/tmp/syslibs/lib/x86_64-linux-gnu'].filter((d) => fs.existsSync(d)).join(':');
const fontDir = process.env.E2E_FONTS || '/tmp/syslibs/usr/share/fonts';
let fontconf = '';
if (fs.existsSync(fontDir) && !fs.existsSync('/usr/share/fonts')) {
  // no system fonts: point fontconfig at an extracted font dir so text renders in screenshots
  fontconf = '/tmp/gaia-e2e-fonts.conf';
  fs.writeFileSync(fontconf, `<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig><dir>${fontDir}</dir><cachedir>/tmp/gaia-e2e-fontcache</cachedir>` +
    ['sans-serif', 'serif', 'monospace', 'system-ui'].map((f) => `<alias><family>${f}</family><prefer><family>Liberation ${f === 'serif' ? 'Serif' : f === 'monospace' ? 'Mono' : 'Sans'}</family></prefer></alias>`).join('') + '</fontconfig>');
}
const launchOptions = {
  args: ['--autoplay-policy=no-user-gesture-required', '--mute-audio', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost'],
  env: { ...process.env, ...(libs ? { LD_LIBRARY_PATH: [libs, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':') } : {}), ...(fontconf ? { FONTCONFIG_FILE: fontconf } : {}) },
};

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  timeout: 40_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: { baseURL: BASE, trace: 'retain-on-failure', screenshot: 'only-on-failure', serviceWorkers: 'block', launchOptions },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 }, launchOptions } },
    { name: 'phone', use: { ...devices['Pixel 7'], launchOptions } },
  ],
  webServer: {
    command: `${PY} scripts/e2e_server.py --port ${PORT} --data /tmp/gaia-e2e-run`,
    url: `${BASE}/api/health`,
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: 'pipe',
  },
});
