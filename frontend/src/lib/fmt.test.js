import { describe, it, expect } from 'vitest';
import { qs, coverUrl, streamUrl } from './api';
import { dur, durLong, bytes, plural, clamp, hexToRgb, hashColor } from './fmt';

describe('formatting helpers', () => {
  it('formats durations', () => {
    expect(dur(0)).toBe('0:00');
    expect(dur(65000)).toBe('1:05');
    expect(dur(3725000)).toBe('1:02:05');
    expect(dur(null)).toContain('–');
  });
  it('formats long durations and bytes', () => {
    expect(durLong(90 * 60000)).toBe('1 hr 30 min');
    expect(durLong(5 * 60000)).toBe('5 min');
    expect(bytes(1536)).toBe('1.5 KB');
    expect(bytes(5)).toBe('5 B');
  });
  it('builds query strings and urls', () => {
    expect(qs({ a: 1, b: '', c: null, d: 'x y' })).toBe('?a=1&d=x+y');
    expect(qs({})).toBe('');
    expect(coverUrl(7, 96)).toBe('/api/covers/7?size=96');
    expect(coverUrl(null)).toBe(null);
    expect(streamUrl(3, 'low')).toBe('/api/tracks/3/stream?quality=low');
  });
  it('misc', () => {
    expect(plural(1, 'song')).toBe('1 song');
    expect(plural(2, 'song')).toBe('2 songs');
    expect(clamp(5, 0, 3)).toBe(3);
    expect(hexToRgb('#2dd4bf')).toEqual([45, 212, 191]);
    expect(hashColor('abc')).toBe(hashColor('abc'));
  });
});
