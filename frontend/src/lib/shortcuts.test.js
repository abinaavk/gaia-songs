import { describe, it, expect } from 'vitest';
import { SHORTCUTS, isTyping } from './shortcuts';

describe('shortcuts', () => {
  it('lists help for each key', () => {
    expect(SHORTCUTS.length).toBeGreaterThan(10);
    expect(SHORTCUTS.every(([k, d]) => k && d)).toBe(true);
  });
  it('detects typing targets', () => {
    expect(isTyping({ tagName: 'INPUT' })).toBe(true);
    expect(isTyping({ tagName: 'DIV', isContentEditable: true })).toBe(true);
    expect(isTyping({ tagName: 'BUTTON' })).toBe(false);
    expect(isTyping(null)).toBe(false);
  });
});
