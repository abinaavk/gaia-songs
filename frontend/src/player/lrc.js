// LRC parsing + active line lookup (pure).
const TS = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;

export function parseLrc(text) {
  if (!text) return [];
  const lines = [];
  let offset = 0;
  for (const raw of String(text).split(/\r?\n/)) {
    const off = /^\[offset:\s*(-?\d+)\]/i.exec(raw);
    if (off) { offset = parseInt(off[1], 10); continue; }
    if (/^\[(ar|ti|al|by|length|re|ve|au):/i.test(raw)) continue;
    const stamps = [];
    let m;
    TS.lastIndex = 0;
    while ((m = TS.exec(raw))) {
      const frac = m[3] ? parseInt(m[3].padEnd(3, '0').slice(0, 3), 10) : 0;
      stamps.push((parseInt(m[1], 10) * 60 + parseInt(m[2], 10)) * 1000 + frac);
    }
    if (!stamps.length) continue;
    const t = raw.replace(TS, '').replace(/<\d+:\d+(?:[.:]\d+)?>/g, '').trim();
    stamps.forEach((s) => lines.push({ t: Math.max(0, s + offset), text: t }));
  }
  return lines.sort((a, b) => a.t - b.t);
}

export const isSynced = (text) => parseLrc(text).length > 0;

/** index of the line active at ms (-1 before first) */
export function activeLine(lines, ms) {
  let lo = 0, hi = lines.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].t <= ms) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}
