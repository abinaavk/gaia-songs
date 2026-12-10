import { describe, it, expect } from 'vitest';
import { ShuffleBag, nextIndex, prevIndex, peekNextIndex, mulberry32, moveItem, indexAfterMove } from './queue';
import { effectiveCrossfadeMs, fadeGains, transitionPlan } from './crossfade';
import { parseLrc, activeLine } from './lrc';
import { livePosition, driftAction, backoffMs, makeSleep, sleepFired, normGain, tsToMs } from './sync-math';

describe('shuffle bag', () => {
  it('plays every index once per round and never repeats immediately', () => {
    const rng = mulberry32(42);
    const bag = new ShuffleBag(rng);
    bag.reset(6, 0);
    let cur = 0;
    const seq = [];
    for (let i = 0; i < 60; i++) {
      const n = bag.take(cur, { wrap: true });
      expect(n).not.toBe(cur);
      seq.push(n); cur = n;
    }
    // first round (5 picks after the current one) covers each of the other indices once
    const round = seq.slice(0, 5);
    expect(new Set(round).size).toBe(5);
    expect(round).not.toContain(0);
  });
  it('does not repeat across the round boundary', () => {
    for (let seed = 1; seed < 40; seed++) {
      const bag = new ShuffleBag(mulberry32(seed));
      bag.reset(3, 1);
      let cur = 1;
      for (let i = 0; i < 30; i++) { const n = bag.take(cur); expect(n).not.toBe(cur); cur = n; }
    }
  });
  it('single track repeats itself only when wrapping', () => {
    const bag = new ShuffleBag(); bag.reset(1, 0);
    expect(bag.take(0, { wrap: false })).toBeNull();
    expect(bag.take(0, { wrap: true })).toBe(0);
  });
  it('previous walks history', () => {
    const bag = new ShuffleBag(mulberry32(3)); bag.reset(5, 0);
    const a = bag.take(0); const b = bag.take(a);
    expect(bag.previous(b)).toBe(a);
  });
  it('resize adds new indices to the bag', () => {
    const bag = new ShuffleBag(mulberry32(5)); bag.reset(2, 0); bag.resize(4);
    const seen = new Set(); let cur = 0;
    for (let i = 0; i < 12; i++) { cur = bag.take(cur); seen.add(cur); }
    expect(seen.has(3)).toBe(true);
  });
});

describe('next/prev/repeat', () => {
  it('sequential and end of queue', () => {
    expect(nextIndex({ length: 3, index: 0 })).toBe(1);
    expect(nextIndex({ length: 3, index: 2 })).toBeNull();
    expect(nextIndex({ length: 3, index: 2, repeat: 'all' })).toBe(0);
  });
  it('repeat one repeats on auto but moves on manual', () => {
    expect(nextIndex({ length: 3, index: 1, repeat: 'one' })).toBe(1);
    expect(nextIndex({ length: 3, index: 1, repeat: 'one', manual: true })).toBe(2);
    expect(nextIndex({ length: 3, index: 2, repeat: 'one', manual: true })).toBe(0);
  });
  it('peek matches without consuming', () => {
    expect(peekNextIndex({ length: 3, index: 0 })).toBe(1);
    expect(peekNextIndex({ length: 3, index: 2 })).toBeNull();
    expect(peekNextIndex({ length: 3, index: 2, repeat: 'all' })).toBe(0);
    const bag = new ShuffleBag(mulberry32(9)); bag.reset(4, 0);
    const p = peekNextIndex({ length: 4, index: 0, shuffle: true, bag });
    expect(nextIndex({ length: 4, index: 0, shuffle: true, bag, manual: true })).toBe(p);
  });
  it('prev restarts after 3s else goes back', () => {
    expect(prevIndex({ length: 3, index: 2, positionMs: 5000 })).toBe(2);
    expect(prevIndex({ length: 3, index: 2, positionMs: 1000 })).toBe(1);
    expect(prevIndex({ length: 3, index: 0, positionMs: 1000 })).toBe(0);
    expect(prevIndex({ length: 3, index: 0, positionMs: 1000, repeat: 'all' })).toBe(2);
  });
  it('queue move helpers', () => {
    expect(moveItem([1, 2, 3, 4], 0, 2)).toEqual([2, 3, 1, 4]);
    expect(indexAfterMove(2, 0, 3)).toBe(1);
    expect(indexAfterMove(1, 3, 0)).toBe(2);
    expect(indexAfterMove(1, 1, 3)).toBe(3);
  });
});

describe('crossfade', () => {
  it('caps at half the track', () => {
    expect(effectiveCrossfadeMs(12, 10000)).toBe(5000);
    expect(effectiveCrossfadeMs(4, 200000)).toBe(4000);
    expect(effectiveCrossfadeMs(0, 200000)).toBe(0);
    expect(effectiveCrossfadeMs(99, 400000)).toBe(12000);
  });
  it('equal power gains', () => {
    const a = fadeGains(0), b = fadeGains(0.5), c = fadeGains(1);
    expect(a.out).toBeCloseTo(1); expect(a.in).toBeCloseTo(0);
    expect(b.out ** 2 + b.in ** 2).toBeCloseTo(1);
    expect(c.in).toBeCloseTo(1);
  });
  it('plans transitions', () => {
    const base = { durationMs: 200000, crossfadeMs: 5000, gapless: true, hasNext: true };
    expect(transitionPlan({ ...base, positionMs: 1000 })).toBe('none');
    expect(transitionPlan({ ...base, positionMs: 190000 })).toBe('preload');
    expect(transitionPlan({ ...base, positionMs: 196000 })).toBe('crossfade');
    expect(transitionPlan({ ...base, crossfadeMs: 0, positionMs: 199900 })).toBe('gapless');
    expect(transitionPlan({ ...base, hasNext: false, positionMs: 199000 })).toBe('none');
    expect(transitionPlan({ ...base, repeatOne: true, positionMs: 196000 })).toBe('preload');
  });
});

describe('lrc', () => {
  const lrc = '[ar:X]\n[00:01.50]Hello\n[00:05.00][00:20.5]Chorus\n[01:00.00]End';
  it('parses and sorts', () => {
    const l = parseLrc(lrc);
    expect(l.map((x) => x.t)).toEqual([1500, 5000, 20500, 60000]);
    expect(l[1].text).toBe('Chorus');
  });
  it('active line', () => {
    const l = parseLrc(lrc);
    expect(activeLine(l, 0)).toBe(-1);
    expect(activeLine(l, 1500)).toBe(0);
    expect(activeLine(l, 21000)).toBe(2);
    expect(activeLine(l, 999999)).toBe(3);
  });
  it('plain text yields no synced lines', () => { expect(parseLrc('just words\nmore')).toEqual([]); });
});

describe('sync math', () => {
  it('live position', () => {
    const s = { track: { duration_ms: 100000 }, position_ms: 1000, server_ts: 5000, is_playing: true };
    expect(livePosition(s, 8000, 0)).toBe(4000);
    expect(livePosition(s, 8000, 1000)).toBe(5000);
    expect(livePosition({ ...s, is_playing: false }, 8000)).toBe(1000);
    expect(livePosition(s, 9e6)).toBe(100000);
    expect(tsToMs(1700000000)).toBe(1700000000000);
  });
  it('drift', () => {
    expect(driftAction(1000, 1100).action).toBe('ok');
    expect(driftAction(1500, 1000).action).toBe('rate');
    expect(driftAction(5000, 1000).action).toBe('seek');
  });
  it('backoff grows and caps', () => {
    const r = () => 0.5;
    expect(backoffMs(0, 500, 30000, r)).toBe(500);
    expect(backoffMs(3, 500, 30000, r)).toBe(4000);
    expect(backoffMs(20, 500, 30000, r)).toBe(30000);
  });
  it('sleep timer', () => {
    const s = makeSleep(15, 0);
    expect(sleepFired(s, { now: 14 * 60000 })).toBe(false);
    expect(sleepFired(s, { now: 15 * 60000 })).toBe(true);
    const e = makeSleep('end');
    expect(sleepFired(e, { trackEnded: false })).toBe(false);
    expect(sleepFired(e, { trackEnded: true })).toBe(true);
  });
  it('normalisation gain', () => {
    expect(normGain({ replaygain_db: -6 })).toBeCloseTo(0.501, 2);
    expect(normGain({ replaygain_db: 6 })).toBe(1);
    expect(normGain({ replaygain_db: -6 }, { enabled: false })).toBe(1);
    expect(normGain({ loudness_lufs: -8 })).toBeCloseTo(0.501, 2);
    expect(normGain({})).toBe(1);
  });
});
