import React, { useEffect, useRef, useState } from 'react';
import { get } from '../../lib/api';
import { useDocTitle } from '../../lib/hooks';
import './admin.css';

export const LICENCES = [
  'CC BY', 'CC BY-SA', 'CC BY-NC', 'CC0', 'Public domain', 'Own work (all rights held)',
  'All rights reserved (with permission)', 'Other',
];

// Accept array, {items}, {results}, {data} or named key.
export function toList(d, ...keys) {
  if (Array.isArray(d)) return d;
  if (!d || typeof d !== 'object') return [];
  for (const k of [...keys, 'items', 'results', 'data']) if (Array.isArray(d[k])) return d[k];
  return [];
}
export const totalOf = (d, list) => (d && typeof d.total === 'number' ? d.total : list.length);
export const nameOf = (v) => (v == null ? '' : typeof v === 'object' ? (v.name || v.title || '') : String(v));

export function PageTitle({ title, children }) {
  useDocTitle(`${title} · Admin`);
  return (
    <div className="row wrap adm-head">
      <h2 className="h-sec" style={{ margin: '0 0 12px' }}>{title}</h2>
      <span className="spacer" />
      {children}
    </div>
  );
}

export function Field({ label, hint, children, className = '' }) {
  return (
    <label className={`field ${className}`}>
      <span>{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

export function Check({ label, checked, onChange, disabled, testid }) {
  return (
    <label className="adm-check">
      <input type="checkbox" checked={!!checked} disabled={disabled} data-testid={testid} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

const BADGE = {
  published: 'ok', approved: 'ok', done: 'ok', complete: 'ok', completed: 'ok', ready: 'ok', succeeded: 'ok', success: 'ok', active: 'ok',
  failed: 'bad', error: 'bad', rejected: 'bad', deleted: 'bad', disabled: 'bad', cancelled: 'bad', canceled: 'bad',
  pending: 'warn', processing: 'warn', queued: 'warn', running: 'warn', draft: 'warn', unpublished: 'warn',
};
export function StatusBadge({ status }) {
  if (!status) return null;
  return <span className={`badge ${BADGE[String(status).toLowerCase()] || ''}`}>{String(status)}</span>;
}

export function Pager({ offset, limit, total, onChange }) {
  if (!total || total <= limit) return null;
  const from = offset + 1, to = Math.min(total, offset + limit);
  return (
    <nav className="row adm-pager" aria-label="Pagination">
      <button className="btn btn-sm" disabled={offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</button>
      <span className="muted" aria-live="polite">{from}–{to} of {total}</span>
      <button className="btn btn-sm" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</button>
    </nav>
  );
}

export function Stat({ label, value }) {
  return <div className="card adm-stat"><div className="adm-stat-v">{value}</div><div className="muted">{label}</div></div>;
}

export const humanKey = (k) => String(k).replace(/_/g, ' ').replace(/\b\w/, (c) => c.toUpperCase());

export function fmtVal(v) {
  if (v == null) return '–';
  if (typeof v === 'number') return Number.isInteger(v) ? v.toLocaleString() : String(Math.round(v * 100) / 100);
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

// Run fn() every ms while the tab is visible and `enabled`.
export function usePoll(fn, ms, enabled = true) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    if (!enabled) return undefined;
    const t = setInterval(() => { if (!document.hidden) ref.current(); }, ms);
    return () => clearInterval(t);
  }, [ms, enabled]);
}

// Debounced search value helper
export function useDebouncedState(initial = '', ms = 300) {
  const [v, setV] = useState(initial);
  const [d, setD] = useState(initial);
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return [v, setV, d];
}

export const splitList = (s) => String(s || '').split(',').map((x) => x.trim()).filter(Boolean);
export const numOrNull = (v) => (v === '' || v == null || isNaN(Number(v)) ? null : Number(v));

export function emptyMeta() {
  return {
    title: '', artist: '', album: '', album_artist: '', track_no: '', disc_no: '', year: '', genres: '', explicit: false,
    composer: '', label: '', isrc: '', lyrics_lrc: '', lyrics_text: '', notes: '',
    licence: '', licence_other: '', credit_text: '', source_url: '', rights_holder: '', rights_confirmed: false,
  };
}
export function metaFromTrack(t = {}) {
  const i = t.info || {};
  const pick = (k) => (t[k] != null ? t[k] : i[k] != null ? i[k] : '');
  const lic = pick('licence');
  const known = LICENCES.includes(lic);
  return {
    ...emptyMeta(),
    title: t.title || '', artist: nameOf(t.artist) || (t.artists || []).map(nameOf).join(', '), album: nameOf(t.album),
    album_artist: nameOf(t.album_artist), track_no: t.track_no ?? '', disc_no: t.disc_no ?? '', year: t.year ?? '',
    genres: (t.genres || []).join(', '), explicit: !!t.explicit,
    composer: pick('composer'), label: pick('label'), isrc: pick('isrc'),
    lyrics_lrc: pick('lyrics_lrc'), lyrics_text: pick('lyrics_text'), notes: pick('notes'),
    licence: lic && !known ? 'Other' : lic, licence_other: lic && !known ? lic : '',
    credit_text: pick('credit_text'), source_url: pick('source_url'), rights_holder: pick('rights_holder'),
    rights_confirmed: !!(t.rights_confirmed || i.rights_confirmed),
  };
}
// Build PATCH body; skipEmpty omits blank fields (used for bulk apply).
export function metaToBody(m, { skipEmpty = false } = {}) {
  const b = {
    title: m.title, artist: m.artist, album: m.album, album_artist: m.album_artist,
    track_no: numOrNull(m.track_no), disc_no: numOrNull(m.disc_no), year: numOrNull(m.year),
    genres: splitList(m.genres), explicit: !!m.explicit,
    composer: m.composer, label: m.label, isrc: m.isrc, lyrics_lrc: m.lyrics_lrc, lyrics_text: m.lyrics_text, notes: m.notes,
    licence: m.licence === 'Other' ? (m.licence_other || 'Other') : m.licence,
    credit_text: m.credit_text, source_url: m.source_url, rights_holder: m.rights_holder, rights_confirmed: !!m.rights_confirmed,
  };
  if (!skipEmpty) return b;
  const o = {};
  Object.entries(b).forEach(([k, v]) => {
    if (v === '' || v === null || (Array.isArray(v) && !v.length) || v === false) return;
    o[k] = v;
  });
  return o;
}

// Shared metadata + rights form.  props: m, set(patch), idp (unique id prefix), showRights, only (array of keys to show)
export function MetaForm({ m, set, showRights = true, bulk = false }) {
  const f = (k) => ({ value: m[k] ?? '', onChange: (e) => set({ [k]: e.target.value }) });
  return (
    <div className="adm-meta">
      <div className="form-grid">
        <Field label="Title"><input className="input" {...f('title')} /></Field>
        <Field label="Artist" hint="Separate several with commas"><input className="input" {...f('artist')} /></Field>
        <Field label="Album"><input className="input" {...f('album')} /></Field>
        <Field label="Album artist"><input className="input" {...f('album_artist')} /></Field>
        <Field label="Track number"><input className="input" type="number" min="0" {...f('track_no')} /></Field>
        <Field label="Disc number"><input className="input" type="number" min="0" {...f('disc_no')} /></Field>
        <Field label="Year"><input className="input" type="number" min="0" max="2100" {...f('year')} /></Field>
        <Field label="Genres" hint="Comma separated"><input className="input" {...f('genres')} /></Field>
        <Field label="Composer"><input className="input" {...f('composer')} /></Field>
        <Field label="Label"><input className="input" {...f('label')} /></Field>
        <Field label="ISRC"><input className="input" {...f('isrc')} /></Field>
      </div>
      <Check label="Explicit content" checked={m.explicit} onChange={(v) => set({ explicit: v })} />
      <div className="form-grid" style={{ marginTop: 12 }}>
        <Field label="Lyrics (synced LRC)"><textarea className="textarea" {...f('lyrics_lrc')} placeholder="[00:12.30] First line" /></Field>
        <Field label="Lyrics (plain text)"><textarea className="textarea" {...f('lyrics_text')} /></Field>
        <Field label="Notes"><textarea className="textarea" {...f('notes')} /></Field>
      </div>
      {showRights && (
        <fieldset className="adm-rights">
          <legend>Rights</legend>
          <div className="form-grid">
            <Field label="Licence">
              <select className="select" {...f('licence')}>
                <option value="">Not specified</option>
                {LICENCES.map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
            </Field>
            {m.licence === 'Other' && <Field label="Licence (free text)"><input className="input" {...f('licence_other')} /></Field>}
            <Field label="Credit text"><input className="input" {...f('credit_text')} /></Field>
            <Field label="Source URL"><input className="input" type="url" {...f('source_url')} placeholder="https://" /></Field>
            <Field label="Rights holder"><input className="input" {...f('rights_holder')} /></Field>
          </div>
          <Check label={bulk ? 'Rights confirmed for all selected files' : 'I confirm we have the rights to publish this track'} checked={m.rights_confirmed} onChange={(v) => set({ rights_confirmed: v })} />
        </fieldset>
      )}
    </div>
  );
}

export async function getFirst(...paths) {
  let err;
  for (const p of paths) {
    try { return await get(p); } catch (e) { err = e; if (e.status !== 404 && e.status !== 405) throw e; }
  }
  throw err;
}
