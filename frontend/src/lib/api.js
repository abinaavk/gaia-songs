// Thin fetch wrapper for the Gaia Songs API. Writes carry X-Request: GaiaSongs.
export class ApiError extends Error {
  constructor(status, code, message) {
    super(message || code || 'Request failed');
    this.status = status;
    this.code = code;
  }
}

const WRITE = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export async function api(path, { method = 'GET', body, form, signal, headers = {}, raw = false } = {}) {
  const opts = { method, credentials: 'same-origin', signal, headers: { ...headers } };
  if (WRITE.has(method)) opts.headers['X-Request'] = 'GaiaSongs';
  if (form) opts.body = form;
  else if (body !== undefined) {
    if (body instanceof Blob || body instanceof ArrayBuffer || ArrayBuffer.isView(body)) opts.body = body;
    else {
      opts.body = JSON.stringify(body);
      opts.headers['Content-Type'] = 'application/json';
    }
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError(0, 'network', 'Cannot reach the server. Check your connection and try again.');
  }
  if (raw) return res;
  const ct = res.headers.get('content-type') || '';
  let data = null;
  if (res.status !== 204) {
    if (ct.includes('json')) data = await res.json().catch(() => null);
    else data = await res.text().catch(() => null);
  }
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/api/auth/') && !path.startsWith('/api/me')) {
      window.dispatchEvent(new CustomEvent('gs:unauthorized'));
    }
    throw new ApiError(res.status, data?.error, data?.message || statusText(res.status));
  }
  return data;
}

function statusText(s) {
  if (s === 401) return 'Please sign in to continue.';
  if (s === 403) return 'You do not have permission to do that.';
  if (s === 404) return 'We could not find that.';
  if (s === 429) return 'Too many attempts. Please wait a moment.';
  if (s >= 500) return 'The server had a problem. Please try again shortly.';
  return 'Something went wrong.';
}

export const get = (p, o) => api(p, o);
export const post = (p, body, o) => api(p, { method: 'POST', body, ...o });
export const put = (p, body, o) => api(p, { method: 'PUT', body, ...o });
export const patch = (p, body, o) => api(p, { method: 'PATCH', body, ...o });
export const del = (p, body, o) => api(p, { method: 'DELETE', body, ...o });

export const qs = (obj) => {
  const u = new URLSearchParams();
  Object.entries(obj || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') u.set(k, v);
  });
  const s = u.toString();
  return s ? `?${s}` : '';
};

export const coverUrl = (id, size = 300) => (id ? `/api/covers/${id}?size=${size}` : null);
/** 'auto' picks a tier from the connection: Low with Data Saver or a slow link, Normal on mobile data, High otherwise. */
let serverTranscodes = true;
/** The server says whether it makes quality tiers. When it doesn't, every song streams as the uploaded file. */
export const setServerTranscodes = (v) => { serverTranscodes = !!v; };
export function resolveQuality(quality, conn = typeof navigator !== 'undefined' ? navigator.connection : null) {
  if (!serverTranscodes) return 'original';
  if (quality !== 'auto') return quality || 'high';
  if (!conn) return 'high';
  if (conn.saveData || /(^|-)2g$/.test(conn.effectiveType || '')) return 'low';
  if (conn.type === 'cellular' || conn.effectiveType === '3g') return 'normal';
  return 'high';
}
export const streamUrl = (id, quality = 'high') => `/api/tracks/${id}/stream?quality=${resolveQuality(quality)}`;
export const friendly = (e) => (e && e.message) || 'Something went wrong.';
