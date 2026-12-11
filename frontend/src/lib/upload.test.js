import { describe, expect, it } from 'vitest';
import { checkFile } from './upload';

const f = (name, size) => ({ name, size, lastModified: 1 });
const limits = { max_upload_mb: 2, extensions: ['.mp3', '.flac'] };

describe('checkFile', () => {
  it('accepts a supported file within the limit', () => {
    expect(checkFile(f('Song.MP3', 1000), limits)).toBeNull();
  });
  it('rejects other types with the allowed list', () => {
    expect(checkFile(f('cover.jpg', 1000), limits)).toMatch(/\.jpg is not a supported audio format\. Use MP3, FLAC/);
    expect(checkFile(f('noext', 1000), limits)).toMatch(/This file type/);
  });
  it('rejects empty and oversized files', () => {
    expect(checkFile(f('a.mp3', 0), limits)).toBe('This file is empty.');
    expect(checkFile(f('a.mp3', 3 * 1024 * 1024), limits)).toBe('This file is larger than the 2 MB limit.');
  });
  it('falls back to defaults when limits are missing', () => {
    expect(checkFile(f('a.opus', 10), {})).toBeNull();
    expect(checkFile(f('a.wav', 600 * 1024 * 1024), {})).toBe('This file is larger than the 500 MB limit.');
  });
});

import { resolveQuality, streamUrl } from './api';

describe('resolveQuality', () => {
  it('keeps a fixed choice', () => {
    expect(resolveQuality('low', { type: 'wifi' })).toBe('low');
    expect(resolveQuality(undefined, null)).toBe('high');
  });
  it('adapts auto to the connection', () => {
    expect(resolveQuality('auto', null)).toBe('high');
    expect(resolveQuality('auto', { saveData: true })).toBe('low');
    expect(resolveQuality('auto', { effectiveType: 'slow-2g' })).toBe('low');
    expect(resolveQuality('auto', { effectiveType: '2g' })).toBe('low');
    expect(resolveQuality('auto', { type: 'cellular', effectiveType: '4g' })).toBe('normal');
    expect(resolveQuality('auto', { effectiveType: '3g' })).toBe('normal');
    expect(resolveQuality('auto', { type: 'wifi', effectiveType: '4g' })).toBe('high');
  });
  it('never sends auto to the server', () => {
    expect(streamUrl(7, 'auto')).not.toContain('auto');
  });
});

import { classifySwipe } from './swipe';

describe('classifySwipe', () => {
  it('reads clear flicks', () => {
    expect(classifySwipe(-80, 5, 200)).toBe('left');
    expect(classifySwipe(90, -10, 200)).toBe('right');
    expect(classifySwipe(4, -70, 150)).toBe('up');
    expect(classifySwipe(-6, 120, 250)).toBe('down');
  });
  it('ignores taps, diagonals and slow drags', () => {
    expect(classifySwipe(10, 8, 100)).toBeNull();
    expect(classifySwipe(60, 60, 200)).toBeNull();
    expect(classifySwipe(-200, 0, 1500)).toBeNull();
  });
});
