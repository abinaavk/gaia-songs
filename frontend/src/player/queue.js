// Pure queue logic: shuffle bag, next/prev index selection, repeat modes. No DOM.

export function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function shuffleInPlace(arr, rng = Math.random) {
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

/**
 * Shuffle bag: every index is played once per "round" before any repeats; the first pick of
 * a new round is never the one played last (no immediate repeats).
 */
export class ShuffleBag {
  constructor(rng = Math.random) {
    this.rng = rng;
    this.bag = [];
    this.history = []; // played indices (for previous)
    this.length = 0;
    this.last = -1;
  }
  reset(length, current = -1) {
    this.length = length;
    this.bag = [];
    this.history = current >= 0 ? [current] : [];
    this.last = current;
    if (length > 1) { this.refill(current); this.bag = this.bag.filter((i) => i !== current); }
  }
  // queue grew/shrank without a restart: drop invalid indices, add new ones
  resize(length) {
    if (length === this.length) return;
    if (length > this.length) for (let i = this.length; i < length; i++) this.bag.splice(Math.floor(this.rng() * (this.bag.length + 1)), 0, i);
    else {
      this.bag = this.bag.filter((i) => i < length);
      this.history = this.history.filter((i) => i < length);
    }
    this.length = length;
  }
  refill(avoid) {
    const b = [];
    for (let i = 0; i < this.length; i++) b.push(i);
    shuffleInPlace(b, this.rng);
    if (b.length > 1 && b[b.length - 1] === avoid) {
      // we pop from the end, so make sure the first pick is not `avoid`
      const k = Math.floor(this.rng() * (b.length - 1));
      [b[b.length - 1], b[k]] = [b[k], b[b.length - 1]];
    }
    this.bag = b;
  }
  /** Peek the index that take() would return (without consuming it). */
  peek(current, { wrap = true } = {}) {
    if (this.length === 0) return null;
    if (this.length === 1) return wrap ? 0 : null;
    if (!this.bag.length) {
      if (!wrap) return null;
      this.refill(current);
    }
    // bag excludes current by construction in take(); guard anyway
    const i = this.bag.findLastIndex ? this.bag.findLastIndex((x) => x !== current) : this.bag.length - 1;
    return i >= 0 ? this.bag[i] : null;
  }
  take(current, opts) {
    const p = this.peek(current, opts);
    if (p == null) return null;
    const at = this.bag.lastIndexOf(p);
    if (at >= 0) this.bag.splice(at, 1);
    this.history.push(p);
    if (this.history.length > 500) this.history.shift();
    this.last = p;
    return p;
  }
  previous(current) {
    // pop current, return the one before
    if (this.history.length && this.history[this.history.length - 1] === current) this.history.pop();
    const p = this.history.length ? this.history[this.history.length - 1] : null;
    if (p != null) this.bag = this.bag.filter((x) => x !== p);
    return p;
  }
}

/**
 * Next index when a track ends ("auto") or user presses next ("manual").
 * returns index or null (queue finished).
 */
export function nextIndex({ length, index, repeat = 'off', shuffle = false, bag, manual = false }) {
  if (!length) return null;
  if (repeat === 'one' && !manual) return index;
  if (shuffle && bag) return bag.take(index, { wrap: repeat !== 'off' || manual });
  const n = index + 1;
  if (n < length) return n;
  return repeat === 'all' || (manual && repeat === 'one') ? 0 : null;
}

export function peekNextIndex({ length, index, repeat = 'off', shuffle = false, bag }) {
  if (!length) return null;
  if (repeat === 'one') return index;
  if (shuffle && bag) return bag.peek(index, { wrap: repeat === 'all' });
  const n = index + 1;
  if (n < length) return n;
  return repeat === 'all' ? 0 : null;
}

/** Previous: restart current track if played > 3s, else go back. */
export function prevIndex({ length, index, repeat = 'off', shuffle = false, bag, positionMs = 0 }) {
  if (!length) return null;
  if (positionMs > 3000) return index;
  if (shuffle && bag) {
    const p = bag.previous(index);
    return p == null ? index : p;
  }
  if (index > 0) return index - 1;
  return repeat === 'all' ? length - 1 : 0;
}

/** Move element in array (queue reorder). */
export function moveItem(arr, from, to) {
  const a = arr.slice();
  if (from < 0 || from >= a.length) return a;
  const [x] = a.splice(from, 1);
  a.splice(Math.max(0, Math.min(a.length, to)), 0, x);
  return a;
}

/** After removing/moving, where does the current index end up? */
export function indexAfterMove(cur, from, to) {
  if (from === cur) return to;
  if (from < cur && to >= cur) return cur - 1;
  if (from > cur && to <= cur) return cur + 1;
  return cur;
}
