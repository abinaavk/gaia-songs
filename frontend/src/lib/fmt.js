export function dur(ms) {
  if (ms == null || isNaN(ms)) return '–:––';
  const s = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${m}:${String(ss).padStart(2, '0')}`;
}
export function durLong(ms) {
  const m = Math.round((ms || 0) / 60000);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} hr ${m % 60} min`;
}
export function bytes(n) {
  if (n == null) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
}
export function dateTime(s) {
  if (!s) return '';
  const d = new Date(typeof s === 'number' ? s * (s < 1e12 ? 1000 : 1) : s);
  return isNaN(d) ? String(s) : d.toLocaleString();
}
export function dateOnly(s) {
  if (!s) return '';
  const d = new Date(typeof s === 'number' ? s * (s < 1e12 ? 1000 : 1) : s);
  return isNaN(d) ? String(s) : d.toLocaleDateString();
}
export function ago(s) {
  if (!s) return '';
  const t = new Date(typeof s === 'number' ? s * (s < 1e12 ? 1000 : 1) : s).getTime();
  if (isNaN(t)) return String(s);
  const d = (Date.now() - t) / 1000;
  if (d < 60) return 'just now';
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  if (d < 86400 * 30) return `${Math.floor(d / 86400)} d ago`;
  return dateOnly(s);
}
export const plural = (n, a, b = a + 's') => `${n} ${n === 1 ? a : b}`;
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export function hexToRgb(h) {
  const m = /^#?([0-9a-f]{6})$/i.exec(h || '');
  if (!m) return [60, 60, 60];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
// deterministic placeholder colour from a string
export function hashColor(str = '') {
  let h = 0;
  for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) >>> 0;
  return `hsl(${h % 360} 45% 32%)`;
}
