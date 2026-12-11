// Device sync (Spotify-Connect style). The server holds authoritative state; only the active device plays audio.
import { createStore } from '../lib/store';
import { get, post, patch } from '../lib/api';
import { settingsStore, toast, toastError, announce } from '../lib/stores';
import { getEngine } from './engine';
import { ShuffleBag, peekNextIndex, nextIndex } from './queue';
import { livePosition, tsToMs, backoffMs } from './sync-math';
import { updateMediaSession, bindMediaActions, setMediaPosition } from './mediasession';

export const playerStore = createStore({
  deviceId: null, deviceName: '', connected: false, state: null, devices: [], blocked: false, buffering: false, skew: 0, sleep: null, ready: false,
});
const ps = () => playerStore.get();
const LSget = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const LSset = (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };

export function guessDevice() {
  const ua = navigator.userAgent || '';
  const os = /Android/.test(ua) ? 'Android' : /iPhone|iPad|iPod/.test(ua) ? 'iOS' : /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'macOS' : /CrOS/.test(ua) ? 'ChromeOS' : /Linux/.test(ua) ? 'Linux' : 'Device';
  const br = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
  const type = /iPad|Tablet/.test(ua) ? 'tablet' : /Mobi|iPhone|Android/.test(ua) ? 'phone' : 'computer';
  return { name: `${br} on ${os}`, type };
}

export const isActive = (s = ps()) => !!s.state && !!s.deviceId && s.state.active_device_id === s.deviceId;

// ---------------------------------------------------------------- queue provider for the engine
const bag = new ShuffleBag();
let bagSig = '';
function qinfo() {
  const s = ps().state;
  if (!s || !s.queue) return null;
  const sig = `${s.queue.length}|${s.queue[0]?.qid}|${s.queue[s.queue.length - 1]?.qid}|${s.shuffle}`;
  const idx = s.queue_index ?? -1;
  if (sig !== bagSig) {
    // keep the bag if only the tail grew
    const grew = bagSig && bagSig.split('|')[3] === String(s.shuffle) && bagSig.split('|')[1] === String(s.queue[0]?.qid) && s.queue.length > Number(bagSig.split('|')[0]);
    if (grew) bag.resize(s.queue.length); else bag.reset(s.queue.length, idx);
    bagSig = sig;
  }
  return { queue: s.queue, index: idx, repeat: s.repeat || 'off', shuffle: !!s.shuffle };
}
const provider = {
  peek() {
    const q = qinfo();
    if (!q || q.index < 0) return null;
    const i = peekNextIndex({ length: q.queue.length, index: q.index, repeat: q.repeat, shuffle: q.shuffle, bag });
    if (i == null || !q.queue[i]) return null;
    return { track: q.queue[i].track, index: i, qid: q.queue[i].qid };
  },
  commit() {
    const q = qinfo();
    if (!q || q.index < 0) return null;
    const i = nextIndex({ length: q.queue.length, index: q.index, repeat: q.repeat, shuffle: q.shuffle, bag, manual: false });
    if (i == null || !q.queue[i]) return null;
    const e = q.queue[i];
    patchState({ queue_index: i, track: e.track, position_ms: 0, server_ts: nowServer(), is_playing: true });
    return { track: e.track, index: i, qid: e.qid };
  },
};

const nowServer = () => Date.now() + ps().skew;
function patchState(p) {
  const s = ps().state;
  if (!s) return;
  playerStore.set({ state: { ...s, ...p } });
}

// ---------------------------------------------------------------- state application
let lastVersion = -1;
let lastAdvance = { at: 0, prevId: null };
export function applyState(raw, { local = false } = {}) {
  if (!raw) return;
  const s = raw.state || raw;
  if (!s || typeof s !== 'object' || !('queue' in s || 'track' in s || 'active_device_id' in s)) return;
  const st = { ...s, server_ts: tsToMs(s.server_ts) };
  const old = ps().state;
  if (!local && typeof st.version === 'number' && old && typeof old.version === 'number' && st.version < old.version) return;
  playerStore.set({ state: st, devices: st.devices || ps().devices });
  lastVersion = st.version ?? lastVersion;
  reconcile(old, st);
  if (!old || old.track?.id !== st.track?.id) {
    updateMediaSession(st.track, st.is_playing);
    if (st.track) announce(`Now playing ${st.track.title} by ${st.track.artist?.name || 'unknown artist'}`);
  } else if (old.is_playing !== st.is_playing) updateMediaSession(st.track, st.is_playing);
}

function reconcile(old, s) {
  const eng = getEngine();
  const me = ps().deviceId;
  if (!me) return;
  if (s.active_device_id !== me) {
    if (eng.track) { eng.stop(); }
    return;
  }
  const dev = (s.devices || []).find((d) => d.id === me);
  const vol = dev && dev.volume != null ? dev.volume : s.volume;
  if (vol != null) eng.setVolume(vol / 100);
  if (!s.track) { if (eng.track) eng.stop(); return; }
  const now = Date.now();
  const expected = livePosition(s, now, ps().skew);
  if (!eng.track || eng.track.id !== s.track.id) {
    const justAdvanced = now - lastAdvance.at < 4000;
    if (eng.track && justAdvanced && s.track.id === lastAdvance.prevId) return; // server has not caught up with our auto-advance yet
    if (eng.track && now - eng.advancedAt < 4000 && s.track.id === eng.track.id) return;
    logPlay(eng.track, eng.getPosition(), false);
    eng.load(s.track, { position: s.is_playing ? expected : s.position_ms || 0, autoplay: !!s.is_playing });
    return;
  }
  if (s.is_playing && !eng.playing) eng.play();
  else if (!s.is_playing && eng.playing) eng.pause();
  const local = eng.getPosition();
  const thr = s.is_playing ? 2000 : 400;
  if (Math.abs(local - expected) > thr && !(old && old.version === s.version)) eng.seek(s.is_playing ? expected : (s.position_ms || 0));
}

// ---------------------------------------------------------------- history
const logged = new Set();
function logPlay(track, ms, completed) {
  if (!track || !(completed || ms >= 30000 || ms >= (track.duration_ms || 1e9) * 0.5)) return;
  const key = `${track.id}:${Math.floor(Date.now() / 20000)}`;
  if (logged.has(key)) return;
  logged.add(key);
  post('/api/history', { track_id: track.id, ms_played: Math.round(ms), completed: !!completed }).catch(() => {});
}

// ---------------------------------------------------------------- commands
export async function cmd(name, args = {}) {
  const { deviceId } = ps();
  if (!deviceId) { toast('Player is still starting. Try again in a moment.'); return null; }
  try {
    const r = await post('/api/player/command', { device_id: deviceId, cmd: name, ...args });
    if (r && (r.state || r.queue || 'is_playing' in r)) applyState(r);
    return r;
  } catch (e) {
    toastError(e);
    resync();
    return null;
  }
}
function optimistic(p) { patchState({ ...p, server_ts: nowServer() }); reconcile(ps().state, ps().state); }

export function togglePlay() {
  const s = ps().state;
  if (!s || !s.track) return;
  if (!s.active_device_id && s.track) { return resumeHere(); }
  const act = (s.devices || ps().devices || []).find((d) => d.id === s.active_device_id);
  if (s.active_device_id !== ps().deviceId && act && act.online === false) return resumeHere(); // the other device went away
  const playing = livePlaying();
  const me = isActive();
  if (me) {
    const eng = getEngine();
    optimistic({ is_playing: !playing, position_ms: eng.getPosition() });
  } else patchState({ is_playing: !playing });
  return cmd(playing ? 'pause' : 'resume');
}
export const livePlaying = () => { const s = ps().state; return !!s && !!s.track && !!s.is_playing; };
export function next() { return cmd('next'); }
export function prev() {
  const eng = getEngine();
  if (isActive() && eng.getPosition() > 3000) return seekTo(0);
  return cmd('prev');
}
export function seekTo(ms) {
  const s = ps().state;
  if (!s || !s.track) return;
  ms = Math.max(0, Math.min(ms, s.track.duration_ms || ms));
  if (isActive()) getEngine().seek(ms);
  patchState({ position_ms: ms, server_ts: nowServer() });
  return cmd('seek', { position_ms: ms });
}
export function seekBy(delta) { return seekTo(currentPosition() + delta); }
export function setVolume(v, targetId) {
  v = Math.max(0, Math.min(100, Math.round(v)));
  const s = ps().state;
  const tgt = targetId || s?.active_device_id || ps().deviceId;
  if (s) {
    const devices = (s.devices || []).map((d) => (d.id === tgt ? { ...d, volume: v } : d));
    patchState({ devices, ...(tgt === s.active_device_id ? { volume: v } : {}) });
    if (tgt === ps().deviceId && isActive()) getEngine().setVolume(v / 100);
    playerStore.set({ devices });
  }
  return cmd('volume', { value: v, target_device_id: tgt });
}
export function toggleMute() {
  const s = ps().state;
  const cur = deviceVolume();
  if (cur > 0) { lastVol = cur; return setVolume(0); }
  return setVolume(lastVol || 60);
  // eslint-disable-next-line no-unreachable
  void s;
}
let lastVol = 60;
export function deviceVolume() {
  const s = ps().state;
  if (!s) return 60;
  const d = (s.devices || []).find((x) => x.id === s.active_device_id) || (s.devices || []).find((x) => x.id === ps().deviceId);
  return d && d.volume != null ? d.volume : s.volume ?? 60;
}
export function toggleShuffle() { const v = !ps().state?.shuffle; patchState({ shuffle: v }); return cmd('shuffle', { value: v }); }
export function cycleRepeat() {
  const cur = ps().state?.repeat || 'off';
  const v = cur === 'off' ? 'all' : cur === 'all' ? 'one' : 'off';
  patchState({ repeat: v });
  return cmd('repeat', { value: v });
}
export function removeFromQueue(qid) { return cmd('queue_remove', { qid }); }
export function moveInQueue(qid, to_index) {
  const s = ps().state;
  if (s) {
    const from = s.queue.findIndex((e) => e.qid === qid);
    if (from >= 0) {
      const q = s.queue.slice();
      const [x] = q.splice(from, 1);
      q.splice(to_index, 0, x);
      const cur = s.queue[s.queue_index]?.qid;
      patchState({ queue: q, queue_index: Math.max(0, q.findIndex((e) => e.qid === cur)) });
    }
  }
  return cmd('queue_move', { qid, to_index });
}
export function clearQueue() { return cmd('queue_clear'); }
export function addToQueue(tracks, nextUp = false) {
  const ids = (Array.isArray(tracks) ? tracks : [tracks]).map((t) => t.id);
  toast(nextUp ? 'Playing next' : 'Added to queue');
  return cmd('queue_add', { track_ids: ids, next: nextUp });
}
// Where a new "play" goes. A click on this device plays here, unless the person picked another device
// from this one (the device picker) and that device is still the one playing: then this device is a remote.
const SSget = (k) => { try { return sessionStorage.getItem(k); } catch { return null; } };
const SSset = (k, v) => { try { if (v) sessionStorage.setItem(k, v); else sessionStorage.removeItem(k); } catch { /* ignore */ } };
let remoteTarget = SSget('gs.remote');
function setRemote(id) { remoteTarget = id && id !== ps().deviceId ? id : null; SSset('gs.remote', remoteTarget); }
export function playTarget() {
  const s = ps().state;
  const me = ps().deviceId;
  if (remoteTarget && s && s.active_device_id === remoteTarget) {
    const d = (s.devices || ps().devices || []).find((x) => x.id === remoteTarget);
    if (!d || d.online !== false) return remoteTarget;
  }
  if (remoteTarget && s && s.active_device_id !== remoteTarget) setRemote(null);
  return me;
}

export function playTracks(tracks, index = 0, context = null) {
  if (!tracks || !tracks.length) return;
  const target = playTarget();
  const base = { target_device_id: target };
  if (context && context.id != null && context.type) return cmd('play', { ...base, context: { type: context.type, id: context.id }, index, track_ids: undefined });
  const lo = Math.max(0, index - 50), hi = Math.min(tracks.length, index + 450);
  return cmd('play', { ...base, track_ids: tracks.slice(lo, hi).map((t) => t.id), index: index - lo, context: context || undefined });
}
export function playContext(type, id, index = 0, title) {
  return cmd('play', { target_device_id: playTarget(), context: { type, id, title }, index });
}
export function playTrackNow(track) { return playTracks([track], 0); }
export function transferTo(id) { setRemote(id); return cmd('transfer', { target_device_id: id }); }
export async function resumeHere() {
  const me = ps().deviceId;
  setRemote(null);
  await cmd('transfer', { target_device_id: me });
  return cmd('resume', { target_device_id: me });
}
export async function renameDevice(name) {
  const { deviceId } = ps();
  LSset('gs.devname', name);
  playerStore.set({ deviceName: name });
  try { await patch(`/api/devices/${deviceId}`, { name }); } catch (e) { toastError(e); }
}

export function currentPosition() {
  const s = ps().state;
  if (!s) return 0;
  if (isActive() && getEngine().track) return getEngine().getPosition();
  return livePosition(s, Date.now(), ps().skew);
}

// ---------------------------------------------------------------- realtime
let es = null, attempt = 0, lastEvent = 0, watchdog = null, hb = null, repTimer = null, reconnectTimer = null, started = false;

export async function resync() {
  try { const s = await get('/api/player/state'); applyState(s); } catch { /* offline */ }
}

// Each browser tab is its own device. Two tabs that shared one id would both think they are the active
// device and play the same song twice, out of step. A Web Lock held for the life of the tab claims an id.
const heldLocks = new Set();
async function claim(id) {
  if (!id) return false;
  if (heldLocks.has(id)) return true;
  const locks = typeof navigator !== 'undefined' && navigator.locks;
  if (!locks || !locks.request) return true;
  return new Promise((resolve) => {
    locks.request(`gs.device.${id}`, { ifAvailable: true }, (lock) => {
      if (!lock) { resolve(false); return undefined; }
      heldLocks.add(id);
      resolve(true);
      return new Promise(() => {}); // keep the lock until the tab closes
    }).catch(() => resolve(true));
  });
}
async function pickDeviceId() {
  for (const id of [SSget('gs.device'), LSget('gs.device')]) if (id && await claim(id)) return id;
  return undefined;
}
async function register() {
  const g = guessDevice();
  const name = LSget('gs.devname') || g.name;
  const id = ps().deviceId && heldLocks.has(ps().deviceId) ? ps().deviceId : await pickDeviceId();
  const r = await post('/api/devices/register', { id, name, type: g.type });
  const did = r.device_id || r.id;
  if (did !== id) await claim(did);
  SSset('gs.device', did);
  LSset('gs.device', did);
  playerStore.set({ deviceId: did, deviceName: r.name || name });
  return did;
}

function connect() {
  clearTimeout(reconnectTimer);
  if (es) es.close();
  const id = ps().deviceId;
  es = new EventSource(`/api/realtime?device_id=${encodeURIComponent(id)}`);
  lastEvent = Date.now();
  es.onopen = () => { attempt = 0; playerStore.set({ connected: true }); resync(); };
  const js = (e) => { try { return JSON.parse(e.data); } catch { return null; } };
  es.addEventListener('state', (e) => { lastEvent = Date.now(); applyState(js(e)); });
  es.addEventListener('devices', (e) => {
    lastEvent = Date.now();
    const d = js(e);
    const list = Array.isArray(d) ? d : d?.devices;
    if (list) { playerStore.set({ devices: list }); const s = ps().state; if (s) playerStore.set({ state: { ...s, devices: list } }); }
  });
  es.addEventListener('device_command', (e) => {
    lastEvent = Date.now();
    const c = js(e);
    if (c && c.cmd === 'volume' && c.value != null && isActive()) getEngine().setVolume(c.value / 100);
  });
  es.addEventListener('toast', (e) => { lastEvent = Date.now(); const d = js(e); toast(d?.message || d?.text || String(d || '')); });
  es.addEventListener('ping', (e) => {
    lastEvent = Date.now();
    const d = js(e);
    const t = tsToMs(d && (d.ts ?? d.server_ts ?? d.time));
    if (t) { const sk = t - Date.now(); if (Math.abs(sk) < 300000) playerStore.set({ skew: Math.round(ps().skew * 0.6 + sk * 0.4) }); }
  });
  es.onerror = () => {
    es.close(); es = null;
    playerStore.set({ connected: false });
    reconnectTimer = setTimeout(async () => { try { await register(); } catch { /* retry */ } connect(); }, backoffMs(attempt++, 1000, 20000));
  };
}

function wireEngine() {
  const eng = getEngine();
  eng.provider = provider;
  const applySettings = () => { const s = settingsStore.get(); eng.configure({ crossfade: s.crossfade, gapless: s.gapless, normalize: s.normalize, quality: s.quality }); };
  applySettings();
  settingsStore.subscribe(applySettings);
  let skips = 0;
  eng.h = {
    onStatus: (st) => playerStore.set({ buffering: !!st.buffering }),
    onBlocked: (b) => playerStore.set({ blocked: b }),
    onProgress: (pos, dur) => setMediaPositionThrottled(pos, dur),
    onAdvance: (info, o) => {
      const prev = lastTrackLogged;
      lastAdvance = { at: Date.now(), prevId: prev?.id };
      if (prev && !o.repeat) logPlay(prev, prev.duration_ms || 0, true); else if (prev) logPlay(prev, prev.duration_ms || 0, true);
      lastTrackLogged = info.track;
      skips = 0;
      reportNow({ track_id: info.track.id, position_ms: 0, is_playing: true, ended: true, queue_index: info.index, qid: info.qid, prev_track_id: prev?.id });
      updateMediaSession(info.track, true);
      announce(`Now playing ${info.track.title} by ${info.track.artist?.name || 'unknown artist'}`);
    },
    onTrack: (t) => { if (!lastTrackLogged || lastTrackLogged.id !== t.id) lastTrackLogged = t; },
    onQueueEnd: (t) => {
      logPlay(t, t.duration_ms || 0, true);
      reportNow({ track_id: t.id, position_ms: t.duration_ms || 0, is_playing: false, ended: true });
    },
    onUnplayable: (t) => {
      toast(`Could not play "${t.title}". Skipping.`, 'error');
      if (++skips <= 5) cmd('next'); else { skips = 0; cmd('pause'); }
    },
    onSleep: () => { playerStore.set({ sleep: null }); cmd('pause'); toast('Sleep timer: playback stopped'); },
  };
  bindMediaActions({
    play: () => { const s = ps().state; if (s && !s.is_playing) togglePlay(); },
    pause: () => { const s = ps().state; if (s && s.is_playing) togglePlay(); },
    next, prev, seek: seekTo, seekBy,
  });
}
let lastTrackLogged = null;
let mpAt = 0;
function setMediaPositionThrottled(pos, dur) {
  const n = Date.now();
  if (n - mpAt < 1000) return;
  mpAt = n;
  setMediaPosition(pos, dur);
}

export function reportNow(extra = {}) {
  const eng = getEngine();
  const { deviceId } = ps();
  if (!deviceId || !isActive()) return;
  const body = { device_id: deviceId, cmd: 'report', position_ms: eng.getPosition(), is_playing: eng.playing, track_id: eng.track?.id, ...extra };
  post('/api/player/command', body).then((r) => { if (r && (r.queue || r.state)) applyState(r); }).catch(() => {});
}

export function setSleep(kind) {
  const sl = getEngine().setSleep(kind);
  playerStore.set({ sleep: sl });
  if (sl) toast(kind === 'end' ? 'Sleep: after this track' : `Sleep timer: ${kind} minutes`);
  else toast('Sleep timer off');
}

export async function startPlayer() {
  if (started) return;
  started = true;
  try {
    wireEngine();
    await register();
    connect();
    await resync();
  } catch (e) {
    started = false;
    toastError(e);
    return;
  }
  playerStore.set({ ready: true });
  hb = setInterval(async () => {
    const eng = getEngine();
    try {
      await post(`/api/devices/${ps().deviceId}/heartbeat`, isActive() ? { position_ms: eng.getPosition(), playing: eng.playing } : {});
    } catch (e) { if (e.status === 404) { try { await register(); connect(); } catch { /* ignore */ } } }
  }, 8000);
  repTimer = setInterval(() => { if (isActive() && getEngine().playing) reportNow(); }, 5000);
  watchdog = setInterval(() => { if (es && Date.now() - lastEvent > 30000) { es.close(); es = null; playerStore.set({ connected: false }); connect(); } }, 5000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') resync(); });
  window.addEventListener('online', () => { connect(); });
  // unlock audio on first gesture (autoplay policy)
  const unlock = () => { const a = getEngine().els[0]; if (!a.src) { a.muted = true; a.play().catch(() => {}); a.pause(); a.muted = false; } window.removeEventListener('pointerdown', unlock); };
  window.addEventListener('pointerdown', unlock, { once: true });
}

export function stopPlayer() {
  started = false;
  if (es) es.close(); es = null;
  clearInterval(hb); clearInterval(repTimer); clearInterval(watchdog);
  getEngine().stop();
  if (ps().deviceId) post(`/api/devices/${ps().deviceId}/heartbeat`, {}).catch(() => {});
  playerStore.set({ state: null, connected: false, ready: false, devices: [] });
}
