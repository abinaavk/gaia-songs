// Generates PWA icons (192, 512, maskable 512) as PNG files with no external dependencies (node:zlib only).
// Draws the Gaia Songs leaf + equalizer mark with simple supersampled rasterisation.
import { deflateSync } from 'node:zlib';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const out = join(dirname(fileURLToPath(import.meta.url)), '..', 'frontend', 'public', 'icons');
mkdirSync(out, { recursive: true });

const crcTable = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (buf) => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
function chunk(type, data) {
  const t = Buffer.from(type), len = Buffer.alloc(4), c = Buffer.alloc(4);
  len.writeUInt32BE(data.length); c.writeUInt32BE(crc(Buffer.concat([t, data])));
  return Buffer.concat([len, t, data, c]);
}
function png(w, h, rgba) {
  const raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) { raw[y * (w * 4 + 1)] = 0; rgba.copy(raw, y * (w * 4 + 1) + 1, y * w * 4, (y + 1) * w * 4); }
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', deflateSync(raw, { level: 9 })), chunk('IEND', Buffer.alloc(0))]);
}

// Geometry in a 32x32 design space. Leaf = region between two quadratic-ish arcs, approximated as a lens.
function inLeaf(x, y) {
  // leaf from (4,27) to (28,4): intersection of two circles
  const ax = 4, ay = 27, bx = 28, by = 4;
  const mx = (ax + bx) / 2, my = (ay + by) / 2, dx = bx - ax, dy = by - ay, d = Math.hypot(dx, dy);
  const r = d * 0.78, hgt = Math.sqrt(r * r - (d / 2) ** 2);
  const nx = -dy / d, ny = dx / d;
  const c1 = [mx + nx * hgt, my + ny * hgt], c2 = [mx - nx * hgt, my - ny * hgt];
  return Math.hypot(x - c1[0], y - c1[1]) <= r && Math.hypot(x - c2[0], y - c2[1]) <= r;
}
function inBars(x, y) {
  const bars = [[9, 22, 18], [13, 22, 14], [17, 22, 10], [21, 22, 16]]; // x, bottom, top
  return bars.some(([bx, bot, top]) => Math.abs(x - bx) <= 1.1 && y >= top && y <= bot);
}
function render(size, { maskable }) {
  const buf = Buffer.alloc(size * size * 4);
  const SS = 3;
  const scale = maskable ? 0.58 : 0.82; // glyph occupies this fraction of the canvas
  const bg = [18, 18, 18], teal = [45, 212, 191], ink = [4, 32, 28];
  const radius = maskable ? 0 : size * 0.22;
  for (let py = 0; py < size; py++) for (let px = 0; px < size; px++) {
    let r = 0, g = 0, b = 0, a = 0;
    for (let sy = 0; sy < SS; sy++) for (let sx = 0; sx < SS; sx++) {
      const X = px + (sx + 0.5) / SS, Y = py + (sy + 0.5) / SS;
      // rounded-square mask for the non-maskable icon
      let inside = true;
      if (radius) {
        const cx = Math.min(Math.max(X, radius), size - radius), cy = Math.min(Math.max(Y, radius), size - radius);
        inside = Math.hypot(X - cx, Y - cy) <= radius;
      }
      if (!inside) continue;
      const gx = ((X / size - 0.5) / scale + 0.5) * 32, gy = ((Y / size - 0.5) / scale + 0.5) * 32;
      let col = bg;
      if (gx >= 0 && gx <= 32 && gy >= 0 && gy <= 32 && inLeaf(gx, gy)) col = inBars(gx, gy) ? ink : teal;
      r += col[0]; g += col[1]; b += col[2]; a += 255;
    }
    const n = SS * SS, i = (py * size + px) * 4;
    const cov = a / 255;
    buf[i] = cov ? Math.round(r / cov) : 0; buf[i + 1] = cov ? Math.round(g / cov) : 0; buf[i + 2] = cov ? Math.round(b / cov) : 0; buf[i + 3] = Math.round(a / n);
  }
  return png(size, size, buf);
}
const targets = [['icon-192.png', 192, false], ['icon-512.png', 512, false], ['maskable-512.png', 512, true]];
for (const [name, size, maskable] of targets) writeFileSync(join(out, name), render(size, { maskable }));
console.log('icons written to', out);
