import React, { useState, useEffect, useCallback, useRef } from 'react';
import { get, qs } from '../lib/api';
import { useDocTitle } from '../lib/hooks';
import { ago, dateTime } from '../lib/fmt';
import Icon from '../components/Icon';
import { Empty, ErrorState, SkeletonRows } from '../components/States';
import './pages.css';

const PAGE = 30;
const TYPES = {
  login: ['user', 'You signed in'], logout: ['logout', 'You signed out'], register: ['user', 'You created your account'],
  password_change: ['key', 'You changed your password'], play: ['play', 'You played'], like: ['heart-fill', 'You liked'],
  unlike: ['heart', 'You unliked'], playlist_create: ['playlist', 'You created the playlist'], playlist_edit: ['edit', 'You edited the playlist'],
  device_transfer: ['devices', 'You moved playback to'], remote_command: ['speaker', 'You controlled'], upload: ['upload', 'You uploaded'],
  contribute: ['plus', 'You contributed'], search: ['search', 'You searched for'], settings_change: ['settings', 'You changed settings'],
};
const FILTER_TYPES = Object.keys(TYPES);
const label = (t) => t.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

function detailText(d) {
  if (d == null || d === '') return '';
  let o = d;
  if (typeof d === 'string') {
    if (!/^[{[]/.test(d.trim())) return d;
    try { o = JSON.parse(d); } catch { return d; }
  }
  if (typeof o !== 'object') return String(o);
  const t = o.track || o.title || o.name || o.query || o.q || o.playlist || o.device || o.device_name || o.filename || o.message;
  if (t && typeof t === 'object') return t.title || t.name || '';
  if (t) {
    const artist = o.artist && (o.artist.name || o.artist);
    return typeof artist === 'string' ? `${t} by ${artist}` : String(t);
  }
  return Object.entries(o).filter(([, v]) => v != null && typeof v !== 'object').map(([k, v]) => `${k}: ${v}`).join(', ');
}

function sentence(ev) {
  const [, base] = TYPES[ev.type] || ['info', label(String(ev.type || 'Event'))];
  const d = detailText(ev.detail);
  const quoted = ['play', 'like', 'unlike', 'playlist_create', 'playlist_edit', 'upload', 'contribute', 'search', 'device_transfer', 'remote_command'];
  if (!d) return base;
  if (quoted.includes(ev.type)) return `${base} “${d}”`;
  return `${base} (${d})`;
}

export default function Activity() {
  useDocTitle('Activity');
  const [type, setType] = useState('');
  const [items, setItems] = useState([]);
  const [more, setMore] = useState(false);
  const [state, setState] = useState({ loading: true, error: null });
  const reqId = useRef(0);

  const load = useCallback(async (offset, replace) => {
    const id = ++reqId.current;
    setState({ loading: true, error: null });
    try {
      const r = await get(`/api/activity${qs({ offset, limit: PAGE, type })}`);
      if (id !== reqId.current) return;
      const list = Array.isArray(r) ? r : (r && r.items) || [];
      const total = r && !Array.isArray(r) && typeof r.total === 'number' ? r.total : null;
      setItems((cur) => {
        const next = replace ? list : [...cur, ...list];
        setMore(total != null ? next.length < total : list.length >= PAGE);
        return next;
      });
      setState({ loading: false, error: null });
    } catch (e) {
      if (id === reqId.current) setState({ loading: false, error: e });
    }
  }, [type]);

  useEffect(() => { setItems([]); load(0, true); }, [load]);

  return (
    <div className="page activity-page">
      <h1 className="h-page">Activity</h1>
      <div className="row wrap" role="group" aria-label="Filter by event type" style={{ gap: 8, marginBottom: 16 }}>
        <button className={`chip ${type === '' ? 'on' : ''}`} aria-pressed={type === ''} onClick={() => setType('')}>All</button>
        {FILTER_TYPES.map((t) => (
          <button key={t} className={`chip ${type === t ? 'on' : ''}`} aria-pressed={type === t} onClick={() => setType(t)}>{label(t)}</button>
        ))}
      </div>
      {state.error && !items.length ? <ErrorState error={state.error} onRetry={() => load(0, true)} />
        : state.loading && !items.length ? <SkeletonRows n={8} />
        : !items.length ? <Empty icon="clock" title="No activity yet">Things you do in Gaia Songs will show up here.</Empty>
        : (
          <>
            <ul className="activity-list" data-testid="activity-list">
              {items.map((ev, i) => (
                <li key={ev.id ?? i} className="activity-item">
                  <span className="activity-ico"><Icon name={(TYPES[ev.type] || ['info'])[0]} size={18} /></span>
                  <span className="activity-text">{sentence(ev)}</span>
                  <time className="muted activity-time" dateTime={ev.created_at} title={dateTime(ev.created_at)}>{ago(ev.created_at)}</time>
                </li>
              ))}
            </ul>
            {state.error && <p role="alert" className="muted">{state.error.message}</p>}
            {more && (
              <div className="row" style={{ justifyContent: 'center', marginTop: 16 }}>
                <button className="btn" disabled={state.loading} onClick={() => load(items.length, false)} data-testid="activity-more">
                  {state.loading ? 'Loading...' : 'Load more'}
                </button>
              </div>
            )}
          </>
        )}
    </div>
  );
}
