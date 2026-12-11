// Optional, user-initiated offline downloads via the Cache API. The service worker never caches /api.
import { useSyncExternalStore } from 'react';
import { streamUrl, coverUrl, resolveQuality } from './api';
import { settingsStore } from './stores';

const CACHE = 'gs-offline-v1';
const META_KEY = 'gs.offline.meta';
const key = (id) => `/offline/track/${id}`;
const coverKey = (id) => `/offline/cover/${id}`;

const hasCaches = () => typeof caches !== 'undefined' && !!caches;

function readMeta() {
  try { const v = JSON.parse(localStorage.getItem(META_KEY) || '{}'); return v && typeof v === 'object' ? v : {}; } catch { return {}; }
}
let meta = readMeta();
let snapshot = { list: sortList(meta), version: 0 };
const subs = new Set();

function sortList(m) { return Object.values(m).sort((a, b) => (b.ts || 0) - (a.ts || 0)); }
function commit() {
  try { localStorage.setItem(META_KEY, JSON.stringify(meta)); } catch { /* ignore */ }
  snapshot = { list: sortList(meta), version: snapshot.version + 1 };
  subs.forEach((f) => f());
}
const subscribe = (f) => { subs.add(f); return () => subs.delete(f); };
const getSnap = () => snapshot;

// id -> object URL. Each one pins a whole song in memory, so only the last few stay alive: enough for the
// playing track, the preloaded next one and a crossfade, without growing over a long offline session.
const urlCache = new Map();
const MAX_URLS = 4;
function revoke(id) {
  const u = urlCache.get(id);
  if (u) { try { URL.revokeObjectURL(u); } catch { /* ignore */ } urlCache.delete(id); }
}

export const offlineSupported = () => hasCaches();
export const isDownloaded = (id) => !!meta[id];
export const listDownloads = () => snapshot.list;
export async function usageBytes() { return Object.values(meta).reduce((s, m) => s + (m.bytes || 0), 0); }

export async function downloadTrack(track, quality) {
  if (!hasCaches()) throw new Error('Offline storage is not available in this browser.');
  const q = resolveQuality(quality || settingsStore.get().quality || 'high');
  const capBytes = (Number(settingsStore.get().offlineCap) || 2048) * 1024 * 1024;
  const existing = meta[track.id] ? meta[track.id].bytes || 0 : 0;
  const used = (await usageBytes()) - existing;
  const res = await fetch(streamUrl(track.id, q), { credentials: 'same-origin' });
  if (!res.ok) throw new Error('Could not download this track.');
  const type = res.headers.get('content-type') || 'audio/mpeg';
  const declared = Number(res.headers.get('content-length')) || 0;
  if (declared && used + declared > capBytes) { try { await res.body?.cancel(); } catch { /* ignore */ } throw new Error('Offline storage cap reached'); }
  const c = await caches.open(CACHE);
  let size;
  if (declared && res.body) {
    // Stream straight into the cache so a whole song never sits in page memory as one blob.
    await c.put(key(track.id), new Response(res.body, { headers: { 'Content-Type': type, 'Content-Length': String(declared) } }));
    size = declared;
  } else {
    const blob = await res.blob();
    if (used + blob.size > capBytes) throw new Error('Offline storage cap reached');
    await c.put(key(track.id), new Response(blob, { headers: { 'Content-Type': blob.type || type, 'Content-Length': String(blob.size) } }));
    size = blob.size;
  }
  if (track.cover_id) {
    try {
      const cr = await fetch(coverUrl(track.cover_id, 300), { credentials: 'same-origin' });
      if (cr.ok) await c.put(coverKey(track.cover_id), cr);
    } catch { /* cover is optional */ }
  }
  revoke(track.id);
  meta = { ...meta, [track.id]: { id: track.id, track, bytes: size, quality: q, ts: Date.now() } };
  commit();
  return meta[track.id];
}

export async function downloadMany(tracks, quality, onProgress) {
  let done = 0, failed = 0, error = null;
  for (const t of tracks) {
    if (!isDownloaded(t.id)) {
      try { await downloadTrack(t, quality); } catch (e) {
        failed++; error = e;
        if (e && e.message === 'Offline storage cap reached') { onProgress && onProgress(done, tracks.length, e); break; }
      }
    }
    done++;
    onProgress && onProgress(done, tracks.length, null);
  }
  return { done, failed, error };
}

export async function removeDownload(id) {
  revoke(id);
  const m = meta[id];
  if (hasCaches()) {
    try {
      const c = await caches.open(CACHE);
      await c.delete(key(id));
      if (m && m.track && m.track.cover_id) {
        const stillUsed = Object.values(meta).some((o) => o.id !== id && o.track && o.track.cover_id === m.track.cover_id);
        if (!stillUsed) await c.delete(coverKey(m.track.cover_id));
      }
    } catch { /* ignore */ }
  }
  const next = { ...meta };
  delete next[id];
  meta = next;
  commit();
}

export async function clearAll() {
  [...urlCache.keys()].forEach(revoke);
  if (hasCaches()) { try { await caches.delete(CACHE); } catch { /* ignore */ } }
  meta = {};
  commit();
}

export async function getOfflineBlobUrl(id) {
  if (urlCache.has(id)) { const u = urlCache.get(id); urlCache.delete(id); urlCache.set(id, u); return u; }
  if (!hasCaches() || !meta[id]) return null;
  try {
    const c = await caches.open(CACHE);
    const r = await c.match(key(id));
    if (!r) return null;
    const url = URL.createObjectURL(await r.blob());
    urlCache.set(id, url);
    while (urlCache.size > MAX_URLS) revoke(urlCache.keys().next().value);
    return url;
  } catch { return null; }
}

export async function getOfflineCoverUrl(coverId) {
  if (!hasCaches() || !coverId) return null;
  try {
    const c = await caches.open(CACHE);
    const r = await c.match(coverKey(coverId));
    return r ? URL.createObjectURL(await r.blob()) : null;
  } catch { return null; }
}

export function useDownloads() {
  const snap = useSyncExternalStore(subscribe, getSnap, getSnap);
  const usage = snap.list.reduce((s, m) => s + (m.bytes || 0), 0);
  return { list: snap.list, usage, isDownloaded };
}
