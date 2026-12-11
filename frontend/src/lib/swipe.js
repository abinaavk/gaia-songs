// Small touch-swipe helper for the phone player. Mouse and pen are ignored so desktop clicks never turn into swipes.
import { useRef } from 'react';

const MIN = 48;      // px a finger has to travel
const MAX_MS = 700;  // slower drags are treated as scrolling or reading, not a swipe

/** 'left' | 'right' | 'up' | 'down' | null, from how far and how fast a touch moved. */
export function classifySwipe(dx, dy, ms) {
  if (ms > MAX_MS) return null;
  const ax = Math.abs(dx), ay = Math.abs(dy);
  if (Math.max(ax, ay) < MIN) return null;
  if (ax > ay * 1.5) return dx < 0 ? 'left' : 'right';
  if (ay > ax * 1.5) return dy < 0 ? 'up' : 'down';
  return null;
}

/**
 * Returns pointer handlers to spread on an element. `on` maps a direction to a callback; `ignore` is a CSS
 * selector for children where swipes should not start (sliders, scrolling lyrics). A click that ends a swipe
 * is swallowed so the element's own tap action does not also fire.
 */
export function useSwipe(on, { ignore } = {}) {
  const start = useRef(null);
  const swallow = useRef(false);
  return {
    onPointerDown(e) {
      if (e.pointerType !== 'touch' || (ignore && e.target.closest?.(ignore))) { start.current = null; return; }
      start.current = { x: e.clientX, y: e.clientY, t: e.timeStamp };
    },
    onPointerCancel() { start.current = null; },
    onPointerUp(e) {
      const s = start.current;
      start.current = null;
      if (!s) return;
      const dir = classifySwipe(e.clientX - s.x, e.clientY - s.y, e.timeStamp - s.t);
      if (dir && on[dir]) { swallow.current = true; setTimeout(() => { swallow.current = false; }, 400); on[dir](); }
    },
    onClickCapture(e) {
      if (swallow.current) { swallow.current = false; e.preventDefault(); e.stopPropagation(); }
    },
  };
}
