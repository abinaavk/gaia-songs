// Pure crossfade / gapless decision logic.

export const MAX_CROSSFADE_MS = 12000;

/** Effective crossfade length: never more than half the shorter track. */
export function effectiveCrossfadeMs(crossfadeSec, durationMs, nextDurationMs = Infinity) {
  const want = Math.max(0, Math.min(12, Number(crossfadeSec) || 0)) * 1000;
  const cap = Math.min(durationMs || 0, nextDurationMs || Infinity) / 2;
  return Math.max(0, Math.min(want, cap));
}

/** Equal-power gains for progress p in [0,1]. */
export function fadeGains(p) {
  const x = Math.max(0, Math.min(1, p));
  return { out: Math.cos(x * Math.PI / 2), in: Math.sin(x * Math.PI / 2) };
}

/**
 * Decide what to do as the current track plays.
 * returns 'none' | 'preload' | 'crossfade' | 'gapless'
 */
export function transitionPlan({ positionMs, durationMs, crossfadeMs, gapless, hasNext, repeatOne = false, preloadMs = 15000 }) {
  if (!hasNext || !durationMs || durationMs <= 0) return 'none';
  const remaining = durationMs - positionMs;
  if (crossfadeMs > 0 && !repeatOne && remaining <= crossfadeMs) return 'crossfade';
  if (gapless && remaining <= 250) return 'gapless';
  if (remaining <= Math.max(preloadMs, crossfadeMs + 5000)) return 'preload';
  return 'none';
}
