import { createStore } from './store';
import { get, put, post, setServerTranscodes } from './api';

const LS = (k, d) => { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch { return d; } };
const LSset = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } };

// ---- auth
export const authStore = createStore({ loaded: false, user: null, config: { registration: false, google: false, setup_needed: false } });
export async function loadAuth() {
  try { const c = await get('/api/auth/config'); setServerTranscodes(c.transcoding !== false); authStore.set({ config: c }); } catch { /* ignore */ }
  try {
    const r = await get('/api/me');
    authStore.set({ user: r.user, loaded: true });
    loadServerSettings();
  } catch {
    authStore.set({ user: null, loaded: true });
  }
}
export async function refreshMe() {
  const r = await get('/api/me');
  authStore.set({ user: r.user });
  return r.user;
}
export async function logout() {
  try { await post('/api/auth/logout'); } catch { /* ignore */ }
  authStore.set({ user: null });
}

// ---- settings (local first, mirrored to /api/settings)
export const SETTING_DEFAULTS = {
  theme: 'dark', accent: '#2dd4bf', density: 'comfortable', crossfade: 0, gapless: true,
  normalize: true, quality: 'high', offlineCap: 2048, showLyrics: true, autoplayOnStart: false,
};
export const ACCENTS = [
  ['Gaia teal', '#2dd4bf'], ['Sky', '#38bdf8'], ['Violet', '#a78bfa'], ['Rose', '#fb7185'], ['Amber', '#fbbf24'], ['Lime', '#a3e635'],
];
export const settingsStore = createStore({ ...SETTING_DEFAULTS, ...LS('gs.settings', {}) });
let saveTimer;
export function updateSettings(patch, { remote = true } = {}) {
  settingsStore.set(patch);
  LSset('gs.settings', settingsStore.get());
  if (remote && authStore.get().user) {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => { put('/api/settings', settingsStore.get()).catch(() => {}); }, 600);
  }
}
async function loadServerSettings() {
  try {
    const s = await get('/api/settings');
    const blob = s && (s.settings || s);
    if (blob && typeof blob === 'object') {
      const clean = {};
      Object.keys(SETTING_DEFAULTS).forEach((k) => { if (blob[k] !== undefined) clean[k] = blob[k]; });
      if (Object.keys(clean).length) { settingsStore.set(clean); LSset('gs.settings', settingsStore.get()); }
    }
  } catch { /* ignore */ }
}
export function applyTheme() {
  const s = settingsStore.get();
  const dark = s.theme === 'system' ? !window.matchMedia('(prefers-color-scheme: light)').matches : s.theme !== 'light';
  const r = document.documentElement;
  r.dataset.theme = dark ? 'dark' : 'light';
  r.dataset.density = s.density;
  r.style.setProperty('--accent', s.accent);
  const ink = luminance(s.accent) > 0.4 ? '#04201c' : '#ffffff';
  r.style.setProperty('--accent-ink', ink);
  const m = document.querySelector('meta[name=theme-color]');
  if (m) m.content = dark ? '#0b0f0e' : '#e9eeec';
}
function luminance(hex) {
  const n = parseInt(hex.slice(1), 16);
  const c = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}

// ---- ui
export const uiStore = createStore({
  sidebarW: LS('gs.sbw', 300), sidebarCollapsed: LS('gs.sbc', false),
  rightPanel: LS('gs.rp', null), npOpen: false, shortcutsOpen: false, menu: null,
  toasts: [], announce: '', libFilter: 'all', deviceMenu: false, headerColor: null,
});
export function setUi(p) {
  uiStore.set(p);
  const s = uiStore.get();
  LSset('gs.sbw', s.sidebarW); LSset('gs.sbc', s.sidebarCollapsed); LSset('gs.rp', s.rightPanel);
}
let tid = 1;
export function toast(message, kind = 'info', ms = 4000) {
  const id = tid++;
  uiStore.set((s) => ({ toasts: [...s.toasts, { id, message, kind }] }));
  setTimeout(() => uiStore.set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })), ms);
}
export const toastError = (e) => toast((e && e.message) || 'Something went wrong.', 'error', 6000);
export const announce = (text) => uiStore.set({ announce: text });
export function setHeaderColor(c) { if (uiStore.get().headerColor !== c) uiStore.set({ headerColor: c }); }
