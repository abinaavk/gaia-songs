// Audio engine: two <audio> elements for gapless + crossfade, retry with backoff, ReplayGain, sleep timer.
// The engine knows nothing about queues: a `provider` ({peek(), commit()}) supplies the next track.
import { streamUrl } from '../lib/api';
import { transitionPlan, effectiveCrossfadeMs, fadeGains } from './crossfade';
import { backoffMs, normGain, sleepFade, sleepFired, makeSleep } from './sync-math';
import { getOfflineBlobUrl } from '../lib/offline';

const MAX_RETRY = 3;

export class AudioEngine {
  constructor() {
    this.els = [new Audio(), new Audio()];
    this.els.forEach((el, i) => {
      el.preload = 'auto';
      el.dataset.testid = `audio-${i}`;
      el.addEventListener('ended', () => this._ended(i));
      el.addEventListener('error', () => this._error(i));
      el.addEventListener('playing', () => { if (this.els[i] === this.el) { this.attempt = 0; this._set({ buffering: false }); this.h.onPlayState?.(true); } });
      el.addEventListener('pause', () => { if (this.els[i] === this.el && !this._internalPause) this.h.onPlayState?.(false); });
      el.addEventListener('waiting', () => { if (this.els[i] === this.el) this._set({ buffering: true }); });
      el.addEventListener('canplay', () => { if (this.els[i] === this.el) this._set({ buffering: false }); });
    });
    this.ci = 0;
    this.track = null;
    this.nextTrack = null;
    this.nextReady = false;
    this.nextLoadToken = 0;
    this.loadToken = 0;
    this.attempt = 0;
    this.vol = 1;
    this.settings = { crossfade: 0, gapless: true, normalize: true, quality: 'high' };
    this.provider = null;
    this.h = {};
    this.fading = null;
    this.sleep = null;
    this.status = { buffering: false };
    this.gapTimer = null;
    this.advancedAt = 0;
    this._timer = setInterval(() => this._tick(), 200);
  }
  get el() { return this.els[this.ci]; }
  get other() { return this.els[1 - this.ci]; }
  _set(p) { Object.assign(this.status, p); this.h.onStatus?.(this.status); }

  configure(s) { this.settings = { ...this.settings, ...s }; this._applyVolume(); }
  setVolume(v01) { this.vol = Math.max(0, Math.min(1, v01)); this._applyVolume(); }
  _gain(track) { return normGain(track, { enabled: this.settings.normalize }); }
  _applyVolume() {
    if (this.fading) return;
    const v = this.vol * this._gain(this.track) * sleepFade(this.sleep);
    this.el.volume = Math.max(0, Math.min(1, v));
  }

  getPosition() { return this.track ? Math.round(this.el.currentTime * 1000) : 0; }
  getDuration() { const d = this.el.duration; return Number.isFinite(d) && d > 0 ? d * 1000 : (this.track?.duration_ms || 0); }
  get playing() { return !!this.track && !this.el.paused && !this.el.ended; }

  async _src(track) {
    try { const off = await getOfflineBlobUrl(track.id); if (off) return off; } catch { /* ignore */ }
    return streamUrl(track.id, this.settings.quality);
  }

  /** Load + (optionally) play a track on the current element. */
  async load(track, { position = 0, autoplay = true } = {}) {
    clearTimeout(this.gapTimer);
    this._stopFade();
    this._clear(this.other);
    this.nextTrack = null; this.nextReady = false;
    const token = ++this.loadToken;
    this.track = track;
    this.attempt = 0;
    this._set({ buffering: true });
    const el = this.el;
    this._internalPause = true;
    el.pause();
    this._internalPause = false;
    const src = await this._src(track);
    if (token !== this.loadToken) return;
    el.src = src;
    this._applyVolume();
    el.currentTime = 0;
    const seekTo = position / 1000;
    if (seekTo > 0.2) {
      const onMeta = () => { try { el.currentTime = seekTo; } catch { /* ignore */ } };
      el.addEventListener('loadedmetadata', onMeta, { once: true });
    }
    this.h.onTrack?.(track);
    if (autoplay) await this.play();
  }

  async play() {
    if (!this.track) return;
    try {
      await this.el.play();
      this.h.onBlocked?.(false);
    } catch (e) {
      if (e && e.name === 'NotAllowedError') this.h.onBlocked?.(true);
      else if (e && e.name !== 'AbortError') this._error(this.ci);
    }
  }
  pause() { this.fading && this._stopFade(); this.el.pause(); }
  seek(ms) { if (this.track) { try { this.el.currentTime = Math.max(0, ms / 1000); } catch { /* ignore */ } } }
  stop() {
    clearTimeout(this.gapTimer);
    this._stopFade();
    this.loadToken++;
    this.track = null; this.nextTrack = null; this.nextReady = false;
    this._clear(this.els[0]); this._clear(this.els[1]);
    this._set({ buffering: false });
  }
  _clear(el) {
    this._internalPause = true;
    el.pause();
    el.removeAttribute('src');
    try { el.load(); } catch { /* ignore */ }
    this._internalPause = false;
  }
  setRate(r) { this.el.playbackRate = r; }

  setSleep(kind) { this.sleep = makeSleep(kind); this._applyVolume(); return this.sleep; }

  // ---- next-track preparation
  async _preload() {
    const info = this.provider?.peek?.();
    if (!info || !info.track) return;
    if (this.track && info.track.id === this.track.id) { this.nextTrack = info.track; this.nextReady = false; return; }
    if (this.nextTrack && this.nextTrack.id === info.track.id && this.nextReady) return;
    const token = ++this.nextLoadToken;
    this.nextTrack = info.track; this.nextReady = false;
    const src = await this._src(info.track);
    if (token !== this.nextLoadToken) return;
    const o = this.other;
    o.src = src; o.volume = 0; o.currentTime = 0;
    o.load();
    this.nextReady = true;
  }

  _tick() {
    if (!this.track) return;
    const el = this.el;
    if (this.sleep && this.sleep.kind === 'time') {
      if (sleepFired(this.sleep)) { this.sleep = null; this.pause(); this.h.onSleep?.(); return; }
      if (!this.fading) this._applyVolume();
    }
    const pos = this.getPosition(), dur = this.getDuration();
    this.h.onProgress?.(pos, dur);
    if (el.paused || this.fading) return;
    const sleepEnd = this.sleep && this.sleep.kind === 'end';
    const peek = sleepEnd ? null : this.provider?.peek?.();
    const repeatOne = !!(peek && peek.track && this.track && peek.track.id === this.track.id);
    const cf = effectiveCrossfadeMs(this.settings.crossfade, dur, peek?.track?.duration_ms);
    const plan = transitionPlan({ positionMs: pos, durationMs: dur, crossfadeMs: repeatOne ? 0 : cf, gapless: this.settings.gapless, hasNext: !!peek, repeatOne });
    if (plan === 'preload' || plan === 'crossfade' || plan === 'gapless') {
      if (!repeatOne && (!this.nextTrack || !peek || this.nextTrack.id !== peek.track.id)) this._preload();
    }
    if (plan === 'crossfade' && this.nextReady && !repeatOne) this._swap(cf);
    else if (plan === 'gapless' || (this.settings.gapless && peek && dur - pos < 400 && this.nextReady && !repeatOne)) {
      if (this.nextReady && !this.gapTimer) {
        this.gapTimer = setTimeout(() => { this.gapTimer = null; if (this.nextReady && !this.fading && this.track) this._swap(0); }, Math.max(0, dur - pos - 30));
      }
    }
  }

  /** Start the preloaded element; fadeMs>0 crossfades. */
  _swap(fadeMs) {
    const info = this.provider?.commit?.();
    if (!info || !info.track) return false;
    const old = this.el, nx = this.other;
    if (!this.nextReady || !this.nextTrack || this.nextTrack.id !== info.track.id) {
      // prediction missed (queue changed) -> cold start
      this._advanceCold(info);
      return true;
    }
    this.ci = 1 - this.ci;
    this.track = info.track;
    this.nextTrack = null; this.nextReady = false;
    this.attempt = 0;
    this.advancedAt = Date.now();
    const target = this.vol * this._gain(info.track) * sleepFade(this.sleep);
    const oldVol = old.volume;
    if (fadeMs > 0) {
      nx.volume = 0;
      this.fading = { t0: performance.now(), ms: fadeMs, old, nx, target, oldVol };
      this._fadeTimer = setInterval(() => this._fadeStep(), 40);
    } else {
      nx.volume = Math.max(0, Math.min(1, target));
      // old element finishes its last few ms on its own, then is cleared in _ended
    }
    nx.play().catch((e) => { if (e && e.name === 'NotAllowedError') this.h.onBlocked?.(true); });
    this.h.onTrack?.(info.track);
    this.h.onAdvance?.(info, { auto: true });
    return true;
  }
  _fadeStep() {
    const f = this.fading;
    if (!f) return;
    const p = (performance.now() - f.t0) / f.ms;
    const g = fadeGains(p);
    f.old.volume = Math.max(0, Math.min(1, f.oldVol * g.out));
    f.nx.volume = Math.max(0, Math.min(1, f.target * g.in));
    if (p >= 1) this._stopFade(true);
  }
  _stopFade(complete = false) {
    const f = this.fading;
    clearInterval(this._fadeTimer);
    this.fading = null;
    if (!f) return;
    this._clear(f.old);
    if (!complete) f.nx.volume = Math.max(0, Math.min(1, f.target));
    else f.nx.volume = Math.max(0, Math.min(1, f.target));
  }

  async _advanceCold(info) {
    this.advancedAt = Date.now();
    await this.load(info.track, { autoplay: true });
    this.h.onAdvance?.(info, { auto: true });
  }

  _ended(i) {
    const el = this.els[i];
    if (el !== this.el) { // old element after a gapless swap
      if (!this.fading) this._clear(el);
      return;
    }
    if (!this.track) return;
    const finished = this.track;
    if (this.sleep && this.sleep.kind === 'end') {
      this.sleep = null;
      this.h.onEnded?.(finished, { sleep: true });
      this.h.onSleep?.();
      this.pause();
      return;
    }
    this.h.onEnded?.(finished, {});
    const peek = this.provider?.peek?.();
    if (peek && peek.track && peek.track.id === finished.id) {
      // repeat one
      this.provider.commit();
      el.currentTime = 0;
      this.play();
      this.h.onAdvance?.(peek, { auto: true, repeat: true });
      return;
    }
    const info = this.provider?.commit?.();
    if (!info) { this.h.onQueueEnd?.(finished); return; }
    if (this.nextReady && this.nextTrack && this.nextTrack.id === info.track.id) {
      // preloaded but gapless timer didn't fire (e.g. tab throttled): start now
      const nx = this.other;
      this.ci = 1 - this.ci;
      this.track = info.track;
      this.nextTrack = null; this.nextReady = false;
      this.advancedAt = Date.now();
      nx.volume = Math.max(0, Math.min(1, this.vol * this._gain(info.track)));
      nx.play().catch(() => {});
      this._clear(el);
      this.h.onTrack?.(info.track);
      this.h.onAdvance?.(info, { auto: true });
    } else this._advanceCold(info);
  }

  _error(i) {
    if (this.els[i] !== this.el || !this.track) return;
    const el = this.el;
    if (!el.getAttribute('src')) return;
    const track = this.track;
    this.attempt += 1;
    if (this.attempt > MAX_RETRY) {
      this.h.onUnplayable?.(track);
      return;
    }
    this._set({ buffering: true });
    const pos = el.currentTime;
    const wasPlaying = !el.paused || this.status.wantPlay;
    const token = this.loadToken;
    setTimeout(async () => {
      if (token !== this.loadToken || this.track !== track) return;
      el.src = await this._src(track);
      if (pos > 0.5) el.addEventListener('loadedmetadata', () => { try { el.currentTime = pos; } catch { /* ignore */ } }, { once: true });
      if (wasPlaying || this.attempt) this.play();
    }, backoffMs(this.attempt - 1));
  }

  destroy() { clearInterval(this._timer); this.stop(); }
}

let inst = null;
export function getEngine() {
  if (!inst) inst = new AudioEngine();
  return inst;
}
