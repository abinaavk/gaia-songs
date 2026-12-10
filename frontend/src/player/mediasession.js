import { coverUrl } from '../lib/api';

export function updateMediaSession(track, playing) {
  if (!('mediaSession' in navigator)) return;
  const ms = navigator.mediaSession;
  if (!track) { ms.metadata = null; ms.playbackState = 'none'; return; }
  try {
    const abs = (u) => (u ? new URL(u, location.origin).href : null);
    ms.metadata = new window.MediaMetadata({
      title: track.title,
      artist: (track.artists && track.artists.length ? track.artists.map((a) => a.name).join(', ') : track.artist?.name) || '',
      album: track.album?.title || '',
      artwork: track.cover_id ? [96, 300, 800].map((s) => ({ src: abs(coverUrl(track.cover_id, s)), sizes: `${s}x${s}`, type: 'image/jpeg' })) : [],
    });
    ms.playbackState = playing ? 'playing' : 'paused';
  } catch { /* ignore */ }
}

export function setMediaPosition(posMs, durMs, rate = 1) {
  if (!('mediaSession' in navigator) || !navigator.mediaSession.setPositionState) return;
  try {
    if (!durMs || !isFinite(durMs)) return;
    navigator.mediaSession.setPositionState({ duration: durMs / 1000, position: Math.min(posMs, durMs) / 1000, playbackRate: rate });
  } catch { /* ignore */ }
}

export function bindMediaActions(a) {
  if (!('mediaSession' in navigator)) return;
  const set = (n, f) => { try { navigator.mediaSession.setActionHandler(n, f); } catch { /* unsupported */ } };
  set('play', () => a.play());
  set('pause', () => a.pause());
  set('previoustrack', () => a.prev());
  set('nexttrack', () => a.next());
  set('seekto', (d) => a.seek(Math.round((d.seekTime || 0) * 1000)));
  set('seekbackward', (d) => a.seekBy(-(d.seekOffset || 10) * 1000));
  set('seekforward', (d) => a.seekBy((d.seekOffset || 10) * 1000));
  set('stop', () => a.pause());
}
