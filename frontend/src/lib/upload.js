// Chunked, resumable uploads shared by the admin uploader and the contribute page.
// - Files are sent in slices (file.slice is lazy), so the browser never reads a whole song into memory.
// - Each slice goes up with XHR so progress moves smoothly on slow mobile connections.
// - An unfinished upload is remembered per file, so adding the same file again resumes it.
// - Network drops are retried with backoff; when the phone goes offline we wait for it to come back.
import { useEffect } from 'react';
import { get, post, del, ApiError } from './api';

export const AUDIO_ACCEPT = 'audio/*,.mp3,.flac,.wav,.aiff,.aif,.m4a,.mp4,.ogg,.oga,.opus,.aac';
const FALLBACK = { max_upload_mb: 500, chunk_size: 5 * 1024 * 1024, extensions: AUDIO_ACCEPT.split(',').filter((x) => x.startsWith('.')) };
const MAX_TRIES = 6;
const LS_KEY = 'gs.uploads.v2';

const fileKey = (f) => `${f.name}|${f.size}|${f.lastModified}`;
export const resumeStore = {
  all() { try { return JSON.parse(localStorage.getItem(LS_KEY) || '{}'); } catch { return {}; } },
  get(f) { return this.all()[fileKey(f)]; },
  set(f, id) { try { const a = this.all(); a[fileKey(f)] = id; localStorage.setItem(LS_KEY, JSON.stringify(a)); } catch { /* ignore */ } },
  drop(f) { try { const a = this.all(); delete a[fileKey(f)]; localStorage.setItem(LS_KEY, JSON.stringify(a)); } catch { /* ignore */ } },
};

let limitsP = null;
export function fetchLimits() {
  if (!limitsP) limitsP = get('/api/uploads/limits').catch(() => { limitsP = null; return FALLBACK; });
  return limitsP;
}

const extOf = (name) => { const m = /\.[^.]+$/.exec(name || ''); return m ? m[0].toLowerCase() : ''; };

/** Returns null when the file looks uploadable, otherwise a short reason a person can act on. */
export function checkFile(file, limits = FALLBACK) {
  const ext = extOf(file.name);
  const exts = limits.extensions || FALLBACK.extensions;
  if (!exts.includes(ext)) return `${ext || 'This file type'} is not a supported audio format. Use ${exts.map((e) => e.slice(1).toUpperCase()).join(', ')}.`;
  if (!file.size) return 'This file is empty.';
  const mb = limits.max_upload_mb || FALLBACK.max_upload_mb;
  if (file.size > mb * 1024 * 1024) return `This file is larger than the ${mb} MB limit.`;
  return null;
}

const sleep = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  signal?.addEventListener('abort', () => { clearTimeout(t); rej(new DOMException('Aborted', 'AbortError')); }, { once: true });
});

function waitOnline(signal) {
  if (typeof navigator === 'undefined' || navigator.onLine !== false) return Promise.resolve();
  return new Promise((res, rej) => {
    const on = () => { window.removeEventListener('online', on); res(); };
    window.addEventListener('online', on);
    signal?.addEventListener('abort', () => { window.removeEventListener('online', on); rej(new DOMException('Aborted', 'AbortError')); }, { once: true });
  });
}

/** PUT one slice with upload progress. Resolves with the parsed JSON body. */
function putSlice(url, blob, { signal, onProgress }) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('PUT', url);
    x.withCredentials = true;
    x.setRequestHeader('X-Request', 'GaiaSongs');
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.responseType = 'json';
    if (onProgress) x.upload.onprogress = (e) => onProgress(e.loaded);
    x.onload = () => {
      const b = x.response || {};
      if (x.status >= 200 && x.status < 300) resolve(b);
      else {
        const e = new ApiError(x.status, b.error, b.message || 'Upload failed.');
        e.body = b;
        reject(e);
      }
    };
    x.onerror = () => reject(new ApiError(0, 'network', 'Connection lost.'));
    x.ontimeout = x.onerror;
    const onAbort = () => x.abort();
    x.onabort = () => reject(new DOMException('Aborted', 'AbortError'));
    signal?.addEventListener('abort', onAbort, { once: true });
    x.send(blob);
  });
}

/**
 * Send `file` to the server. Resolves with the upload id once every byte is stored; finishing the upload
 * (creating the track or submission) is the caller's job.
 *   base:       '/api/uploads' (any signed-in user) or '/api/admin/uploads'
 *   onProgress: (sentBytes) => void
 *   onUploadId: (id) => void   called as soon as the server assigned one (lets the caller cancel it)
 */
export async function sendFile(file, { base = '/api/uploads', signal, onProgress, onUploadId } = {}) {
  let id = resumeStore.get(file);
  let chunk = FALLBACK.chunk_size;
  let offset = 0;
  if (id) {
    try {
      const r = await get(`${base}/${id}`, { signal });
      if (r.size !== file.size) throw new Error('size changed');
      offset = Number(r.received) || 0;
    } catch (e) { if (e.name === 'AbortError') throw e; id = null; resumeStore.drop(file); }
  }
  if (!id) {
    const r = await post(base, { filename: file.name, size: file.size }, { signal });
    id = r.upload_id; chunk = r.chunk_size || chunk; offset = 0;
    resumeStore.set(file, id);
  }
  onUploadId?.(id);
  onProgress?.(offset);
  let tries = 0;
  while (offset < file.size) {
    const end = Math.min(file.size, offset + chunk);
    const at = offset;
    try {
      await waitOnline(signal);
      const r = await putSlice(`${base}/${id}?offset=${at}`, file.slice(at, end), { signal, onProgress: (n) => onProgress?.(Math.min(file.size, at + n)) });
      offset = typeof r.received === 'number' ? r.received : end;
      tries = 0;
      onProgress?.(offset);
    } catch (e) {
      if (e.name === 'AbortError') throw e;
      if (e.status === 409 && e.body && typeof e.body.received === 'number') { offset = e.body.received; continue; }
      if (e.status === 404) { resumeStore.drop(file); throw new ApiError(404, 'gone', 'This upload expired. Add the file again to restart it.'); }
      if ((e.status === 0 || e.status === 429 || e.status >= 500) && ++tries < MAX_TRIES) {
        onProgress?.(at);
        await sleep(Math.min(15000, 1000 * 2 ** (tries - 1)), signal);
        continue;
      }
      throw e;
    }
  }
  return id;
}

export async function cancelUpload(file, id, base = '/api/uploads') {
  resumeStore.drop(file);
  if (id) { try { await del(`${base}/${id}`); } catch { /* best effort */ } }
}

export const forgetFile = (file) => resumeStore.drop(file);

// ---- keep the phone awake and warn before leaving while files are being sent
let wakeLock = null;
let holders = 0;
async function acquire() {
  try { if ('wakeLock' in navigator && document.visibilityState === 'visible' && !wakeLock) { wakeLock = await navigator.wakeLock.request('screen'); wakeLock.addEventListener('release', () => { wakeLock = null; }); } } catch { /* not allowed */ }
}
const onVisible = () => { if (holders > 0 && document.visibilityState === 'visible') acquire(); };
const onBeforeUnload = (e) => { e.preventDefault(); e.returnValue = ''; };

/** Call with true while uploads are running and false when they stop. */
export function setUploading(active) {
  if (typeof window === 'undefined') return;
  if (active) {
    holders += 1;
    if (holders === 1) {
      acquire();
      document.addEventListener('visibilitychange', onVisible);
      window.addEventListener('beforeunload', onBeforeUnload);
    }
  } else if (holders > 0) {
    holders -= 1;
    if (holders === 0) {
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('beforeunload', onBeforeUnload);
      try { wakeLock?.release(); } catch { /* ignore */ }
      wakeLock = null;
    }
  }
}

/** React hook form: keeps the screen on while `active`. */
export function useUploadGuard(active) {
  useEffect(() => {
    if (!active) return undefined;
    setUploading(true);
    return () => setUploading(false);
  }, [active]);
}
