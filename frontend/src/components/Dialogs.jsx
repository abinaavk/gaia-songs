import React, { useEffect, useState } from 'react';
import Modal from './Modal';
import Icon from './Icon';
import Cover from './Cover';
import { useStore } from '../lib/store';
import { uiStore, toast, toastError } from '../lib/stores';
import { get, post, patch, api } from '../lib/api';
import { closeDialog, openDialog } from './ContextMenu';
import { bytes, dur } from '../lib/fmt';
import { go } from '../lib/nav';

export default function Dialogs() {
  const d = useStore(uiStore, (s) => s.dialog);
  if (!d) return null;
  const P = d.props || {};
  switch (d.kind) {
    case 'addToPlaylist': return <AddToPlaylist {...P} />;
    case 'trackInfo': return <TrackInfo {...P} />;
    case 'playlistEdit': return <PlaylistEdit {...P} />;
    case 'importM3U': return <ImportM3U {...P} />;
    default: return null;
  }
}

function AddToPlaylist({ tracks }) {
  const [lists, setLists] = useState(null);
  const [q, setQ] = useState('');
  const [name, setName] = useState('');
  useEffect(() => { get('/api/playlists').then((r) => setLists(Array.isArray(r) ? r : r.items || r.playlists || [])).catch(toastError); }, []);
  const ids = tracks.map((t) => t.id);
  const add = async (p) => {
    try { await post(`/api/playlists/${p.id}/tracks`, { track_ids: ids }); toast(`Added to ${p.name || p.title}`); closeDialog(); } catch (e) { toastError(e); }
  };
  const create = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    try { const p = await post('/api/playlists', { name: name.trim() }); await post(`/api/playlists/${p.id || p.playlist?.id}/tracks`, { track_ids: ids }); toast(`Added to ${name}`); closeDialog(); } catch (er) { toastError(er); }
  };
  const shown = (lists || []).filter((p) => !p.rules && (p.name || p.title || '').toLowerCase().includes(q.toLowerCase()));
  return (
    <Modal title="Add to playlist" onClose={closeDialog}>
      <form onSubmit={create} className="row" style={{ marginBottom: 12 }}>
        <label className="sr-only" htmlFor="np-name">New playlist name</label>
        <input id="np-name" className="input" placeholder="New playlist name" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn btn-primary" type="submit" disabled={!name.trim()}>Create</button>
      </form>
      <label className="sr-only" htmlFor="pl-filter">Find a playlist</label>
      <input id="pl-filter" className="input" placeholder="Find a playlist" value={q} onChange={(e) => setQ(e.target.value)} style={{ marginBottom: 8 }} />
      {lists === null ? <p className="muted">Loading…</p> : shown.length === 0 ? <p className="muted">No playlists yet. Create one above.</p> : (
        <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {shown.map((p) => (
            <li key={p.id}><button className="dev" onClick={() => add(p)}><Cover id={p.cover_id} size={96} icon="playlist" /><span style={{ width: 40, display: 'none' }} /><span className="nm">{p.name || p.title}</span></button></li>
          ))}
        </ul>
      )}
    </Modal>
  );
}

function TrackInfo({ track }) {
  const [t, setT] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => { get(`/api/tracks/${track.id}`).then(setT).catch(setErr); }, [track.id]);
  const info = t?.info || {};
  const rows = [
    ['Title', track.title], ['Artist', (track.artists || [track.artist]).map((a) => a?.name).filter(Boolean).join(', ')], ['Album', track.album?.title], ['Year', track.year],
    ['Genres', (track.genres || []).join(', ')], ['Duration', dur(track.duration_ms)],
    ['Codec', info.codec], ['Bitrate', info.bitrate ? `${Math.round(info.bitrate / (info.bitrate > 5000 ? 1000 : 1))} kbps` : ''], ['Sample rate', info.sample_rate ? `${info.sample_rate} Hz` : ''], ['Channels', info.channels],
    ['Composer', info.composer], ['Label', info.label], ['ISRC', info.isrc],
    ['Licence', info.licence], ['Credit', info.credit_text], ['Source', info.source_url],
  ].filter(([, v]) => v !== undefined && v !== null && v !== '');
  return (
    <Modal title="Track info" onClose={closeDialog}>
      {err && <p className="form-error">{err.message}</p>}
      <div className="card-info" style={{ marginTop: 0 }}><dl style={{ margin: 0, display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '6px 14px' }}>
        {rows.map(([k, v]) => (<React.Fragment key={k}><dt className="muted">{k}</dt><dd style={{ margin: 0, overflowWrap: 'anywhere' }}>{k === 'Source' && /^https?:/.test(v) ? <a href={v} target="_blank" rel="noreferrer noopener" style={{ textDecoration: 'underline' }}>{v}</a> : String(v)}</dd></React.Fragment>))}
      </dl></div>
      {info.notes && <p className="muted">{info.notes}</p>}
    </Modal>
  );
}

const FIELDS = [['genre', 'Genre'], ['artist', 'Artist'], ['album', 'Album'], ['year', 'Year'], ['liked', 'Liked'], ['title', 'Title'], ['plays', 'Play count']];
const OPS = [['is', 'is'], ['contains', 'contains'], ['gt', 'greater than'], ['lt', 'less than']];

function PlaylistEdit({ playlist, onSaved }) {
  const editing = !!playlist;
  const [name, setName] = useState(playlist?.name || '');
  const [desc, setDesc] = useState(playlist?.description || '');
  const [isPublic, setPublic] = useState(!!playlist?.public);
  const [smart, setSmart] = useState(!!playlist?.rules);
  const r0 = playlist?.rules && typeof playlist.rules === 'object' ? playlist.rules : null;
  const [match, setMatch] = useState(r0?.match || 'all');
  const [conds, setConds] = useState(r0?.conditions || [{ field: 'genre', op: 'is', value: '' }]);
  const [limit, setLimit] = useState(r0?.limit || 50);
  const [sort, setSort] = useState(r0?.sort || 'random');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const setC = (i, p) => setConds((c) => c.map((x, k) => (k === i ? { ...x, ...p } : x)));
  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) { setErr('Give your playlist a name.'); return; }
    setBusy(true);
    const body = { name: name.trim(), description: desc, public: isPublic };
    if (smart) body.rules = { match, conditions: conds.filter((c) => c.field), limit: Number(limit) || 50, sort };
    try {
      let p;
      if (editing) p = await patch(`/api/playlists/${playlist.id}`, body); else p = await post('/api/playlists', body);
      closeDialog();
      toast(editing ? 'Playlist saved' : 'Playlist created');
      onSaved ? onSaved(p) : go(`/playlist/${p.id || p.playlist?.id}`);
    } catch (er) { setErr(er.message); } finally { setBusy(false); }
  };
  return (
    <Modal title={editing ? 'Edit playlist' : 'Create playlist'} onClose={closeDialog} wide={smart}>
      <form onSubmit={submit}>
        <div className="field"><label htmlFor="pl-name">Name</label><input id="pl-name" className="input" value={name} onChange={(e) => setName(e.target.value)} autoFocus /></div>
        <div className="field"><label htmlFor="pl-desc">Description</label><textarea id="pl-desc" className="textarea" value={desc} onChange={(e) => setDesc(e.target.value)} /></div>
        <label className="check field"><input type="checkbox" checked={isPublic} onChange={(e) => setPublic(e.target.checked)} />Visible to other users</label>
        <label className="check field"><input type="checkbox" checked={smart} onChange={(e) => setSmart(e.target.checked)} data-testid="smart-toggle" />Smart playlist (fills automatically from rules)</label>
        {smart && (
          <div className="card" style={{ marginBottom: 12 }}>
            <div className="row" style={{ marginBottom: 8 }}>
              <label htmlFor="pl-match">Match</label>
              <select id="pl-match" className="select" style={{ width: 'auto' }} value={match} onChange={(e) => setMatch(e.target.value)}><option value="all">all rules</option><option value="any">any rule</option></select>
            </div>
            {conds.map((c, i) => (
              <div className="row wrap" key={i} style={{ marginBottom: 8 }}>
                <select aria-label="Field" className="select" style={{ width: 'auto' }} value={c.field} onChange={(e) => setC(i, { field: e.target.value })}>{FIELDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                <select aria-label="Operator" className="select" style={{ width: 'auto' }} value={c.op} onChange={(e) => setC(i, { op: e.target.value })}>{OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                <input aria-label="Value" className="input" style={{ flex: 1, minWidth: 120 }} value={c.value ?? ''} onChange={(e) => setC(i, { value: e.target.value })} />
                <button type="button" className="icon-btn" aria-label="Remove rule" onClick={() => setConds((x) => x.filter((_, k) => k !== i))}><Icon name="close" /></button>
              </div>
            ))}
            <button type="button" className="btn btn-sm" onClick={() => setConds((c) => [...c, { field: 'genre', op: 'is', value: '' }])}>Add rule</button>
            <div className="row" style={{ marginTop: 12 }}>
              <label htmlFor="pl-limit">Limit</label><input id="pl-limit" type="number" min="1" max="1000" className="input" style={{ width: 90 }} value={limit} onChange={(e) => setLimit(e.target.value)} />
              <label htmlFor="pl-sort">Order</label>
              <select id="pl-sort" className="select" style={{ width: 'auto' }} value={sort} onChange={(e) => setSort(e.target.value)}><option value="random">Random</option><option value="recent">Recently added</option><option value="plays">Most played</option><option value="title">Title</option></select>
            </div>
          </div>
        )}
        {err && <div className="form-error" role="alert">{err}</div>}
        <div className="modal-foot" style={{ padding: 0 }}>
          <button type="button" className="btn" onClick={closeDialog}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={busy}>{editing ? 'Save' : 'Create'}</button>
        </div>
      </form>
    </Modal>
  );
}

function ImportM3U() {
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const submit = async (e) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    try {
      const form = new FormData();
      form.append('file', file);
      form.append('name', file.name.replace(/\.[^.]+$/, ''));
      const r = await api('/api/playlists/import-m3u', { method: 'POST', form });
      closeDialog();
      const matched = r.matched ?? r.imported;
      toast(matched != null ? `Imported ${matched} tracks${r.missing ? `, ${r.missing} not found` : ''}` : 'Playlist imported');
      go(`/playlist/${r.id || r.playlist?.id}`);
    } catch (er) { setErr(er.message); } finally { setBusy(false); }
  };
  return (
    <Modal title="Import M3U playlist" onClose={closeDialog}>
      <form onSubmit={submit}>
        <div className="field"><label htmlFor="m3u">M3U / M3U8 file</label><input id="m3u" type="file" accept=".m3u,.m3u8,audio/x-mpegurl" onChange={(e) => setFile(e.target.files[0])} data-testid="m3u-input" />
          <span className="hint">Tracks are matched against your library by title and artist.</span></div>
        {err && <div className="form-error" role="alert">{err}</div>}
        <div className="modal-foot" style={{ padding: 0 }}><button type="button" className="btn" onClick={closeDialog}>Cancel</button><button className="btn btn-primary" disabled={!file || busy}>Import</button></div>
      </form>
    </Modal>
  );
}
export { openDialog };
