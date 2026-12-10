// Pure helpers for device sync: live position, drift correction, backoff, sleep timer.

/** Server-authoritative live position. skewMs = serverNow - clientNow (estimated). */
export function livePosition(state, nowMs, skewMs = 0) {
  if (!state || !state.track) return 0;
  const base = state.position_ms || 0;
  if (!state.is_playing) return Math.min(base, state.track.duration_ms || base);
  const serverNow = nowMs + skewMs;
  const elapsed = Math.max(0, serverNow - (state.server_ts || serverNow));
  return Math.min(base + elapsed, state.track.duration_ms || Infinity);
}

/** server_ts may be seconds or ms; normalise to ms */
export function tsToMs(ts) {
  if (ts == null) return null;
  return ts < 1e11 ? ts * 1000 : ts;
}

/** 'ok' | 'seek' | 'rate' for local vs expected position. */
export function driftAction(localMs, expectedMs, { hard = 1500, soft = 250 } = {}) {
  const d = localMs - expectedMs;
  if (Math.abs(d) >= hard) return { action: 'seek', delta: d };
  if (Math.abs(d) >= soft) return { action: 'rate', rate: d > 0 ? 0.97 : 1.03, delta: d };
  return { action: 'ok', delta: d };
}

export function backoffMs(attempt, base = 500, max = 30000, rng = Math.random) {
  const raw = Math.min(max, base * 2 ** attempt);
  return Math.round(raw * (0.75 + rng() * 0.5));
}

/** Sleep timer: kind = number of minutes or 'end'. */
export function makeSleep(kind, now = Date.now()) {
  if (!kind) return null;
  if (kind === 'end') return { kind: 'end' };
  return { kind: 'time', at: now + kind * 60000, minutes: kind };
}
export function sleepFired(sleep, { now = Date.now(), trackEnded = false } = {}) {
  if (!sleep) return false;
  if (sleep.kind === 'end') return trackEnded;
  return now >= sleep.at;
}
// fade volume factor during the last 10s of a timed sleep
export function sleepFade(sleep, now = Date.now()) {
  if (!sleep || sleep.kind !== 'time') return 1;
  const left = sleep.at - now;
  return left > 10000 ? 1 : Math.max(0, left / 10000);
}

/** Does the active device have a stale heartbeat? */
export function activeStale(lastHeartbeatMs, now, timeoutMs = 20000) {
  return now - lastHeartbeatMs > timeoutMs;
}

/** Normalisation: ReplayGain dB (or LUFS) -> linear gain, capped to 1 (element.volume can't amplify). */
export function normGain(track, { enabled = true, targetLufs = -14 } = {}) {
  if (!enabled || !track) return 1;
  const i = track.info || {};
  let db = track.replaygain_db ?? track.replaygain_track_gain ?? i.replaygain_db ?? i.replaygain_track_gain;
  if (db == null) {
    const l = track.loudness_lufs ?? i.loudness_lufs ?? track.loudness ?? i.loudness;
    if (l != null) db = targetLufs - Number(l);
  }
  if (db == null || isNaN(Number(db))) return 1;
  let g = 10 ** (Number(db) / 20);
  const peak = Number(track.replaygain_peak ?? i.replaygain_peak);
  if (peak > 0) g = Math.min(g, 1 / peak);
  return Math.max(0, Math.min(1, g));
}
