import React, { useCallback, useEffect, useRef, useState } from 'react';
import Icon from '../../components/Icon';
import { api, get, post, patch, del } from '../../lib/api';
import { bytes } from '../../lib/fmt';
import { toast, toastError, announce } from '../../lib/stores';
import { PageTitle, Field, StatusBadge, MetaForm, emptyMeta, metaFromTrack, metaToBody, getFirst, usePoll } from './common';
import { uploadTrackCover } from './TrackEditModal';

const CONCURRENCY = 2;
const LS_KEY = 'gs.admin.uploads';
const fileId = (f) => `${f.name}|${f.size}|${f.lastModified}`;
const store = {
  all() { try { return JSON.parse(localStorage.getItem(LS_KEY) || '{}'); } catch { return {}; } },
  get(f) { return this.all()[fileId(f)]; },
  set(f, id) { try { const a = this.all(); a[fileId(f)] = id; localStorage.setItem(LS_KEY, JSON.stringify(a)); } catch { /* ignore */ } },
  drop(f) { try { const a = this.all(); delete a[fileId(f)]; localStorage.setItem(LS_KEY, JSON.stringify(a)); } catch { /* ignore */ } },
};
const DONE = ['done', 'complete', 'completed', 'succeeded', 'success', 'ready', 'finished'];
const FAIL = ['failed', 'error', 'cancelled', 'canceled'];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let seq = 1;

export default function Upload() {
  const [items, setItems] = useState([]);
  const ref = useRef([]);
  const ctrls = useRef({});
  const [over, setOver] = useState(false);
  const inputRef = useRef(null);
  const [bulk, setBulk] = useState(emptyMeta());
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);

  const upd = useCallback((key, patchObj) => {
    ref.current = ref.current.map((i) => (i.key === key ? { ...i, ...(typeof patchObj === 'function' ? patchObj(i) : patchObj) } : i));
    setItems(ref.current);
  }, []);
  const find = (key) => ref.current.find((i) => i.key === key);

  const runUpload = useCallback(async (key) => {
    const it = find(key);
    if (!it) return;
    const file = it.file;
    const ac = new AbortController();
    ctrls.current[key] = ac;
    try {
      let id = store.get(file);
      let chunk = 4 * 1024 * 1024;
      let received = 0;
      if (id) {
        try { const r = await get(`/api/admin/uploads/${id}`, { signal: ac.signal }); received = Number(r.received) || 0; if (r.chunk_size) chunk = r.chunk_size; } catch (e) { if (e.name === 'AbortError') throw e; id = null; store.drop(file); }
      }
      if (!id) {
        const r = await post('/api/admin/uploads', { filename: file.name, size: file.size }, { signal: ac.signal });
        id = r.upload_id; chunk = r.chunk_size || chunk; received = 0;
        store.set(file, id);
      }
      upd(key, { uploadId: id, sent: received, error: null });
      let offset = received;
      while (offset < file.size) {
        const blob = file.slice(offset, Math.min(file.size, offset + chunk));
        let attempt = 0;
        for (;;) {
          try {
            const r = await api(`/api/admin/uploads/${id}?offset=${offset}`, { method: 'PUT', body: blob, headers: { 'Content-Type': 'application/octet-stream' }, signal: ac.signal });
            offset = r && typeof r.received === 'number' ? r.received : offset + blob.size;
            break;
          } catch (e) {
            if (e.name === 'AbortError') throw e;
            if (e.status === 409) { // offset mismatch: re-sync
              const r = await get(`/api/admin/uploads/${id}`, { signal: ac.signal });
              offset = Number(r.received) || 0; break;
            }
            if ((e.status === 0 || e.status >= 500) && ++attempt < 4) { await sleep(800 * attempt); continue; }
            throw e;
          }
        }
        upd(key, { sent: Math.min(offset, file.size) });
      }
      const r = await post(`/api/admin/uploads/${id}/complete`, {}, { signal: ac.signal });
      store.drop(file);
      upd(key, { status: 'processing', sent: file.size, jobId: r.job_id, trackId: r.track_id, jobStatus: 'queued', meta: { ...emptyMeta(), title: file.name.replace(/\.[^.]+$/, '') } });
      announce(`${file.name} uploaded, processing`);
    } catch (e) {
      if (e.name === 'AbortError') return;
      upd(key, { status: 'error', error: e.message || 'Upload failed' });
    } finally {
      delete ctrls.current[key];
      pump();
    }
  }, []); // eslint-disable-line

  const pump = useCallback(() => {
    let active = ref.current.filter((i) => i.status === 'uploading').length;
    for (const i of ref.current) {
      if (active >= CONCURRENCY) break;
      if (i.status === 'queued') { upd(i.key, { status: 'uploading' }); active++; runUpload(i.key); }
    }
  }, [upd, runUpload]);

  const addFiles = (list) => {
    const files = [...list];
    if (!files.length) return;
    const fresh = files.map((file) => ({ key: `f${seq++}`, file, status: 'queued', sent: 0, resumed: !!store.get(file), meta: null, dirty: false }));
    ref.current = [...ref.current, ...fresh];
    setItems(ref.current);
    pump();
  };

  const pause = (i) => { ctrls.current[i.key]?.abort(); upd(i.key, { status: 'paused' }); setTimeout(pump, 0); };
  const resume = (i) => { upd(i.key, { status: 'queued', error: null }); pump(); };
  const cancel = async (i) => {
    ctrls.current[i.key]?.abort();
    if (i.uploadId && ['uploading', 'paused', 'error', 'queued'].includes(i.status)) { try { await del(`/api/admin/uploads/${i.uploadId}`); } catch { /* best effort */ } }
    store.drop(i.file);
    ref.current = ref.current.filter((x) => x.key !== i.key);
    setItems(ref.current);
    pump();
  };

  // poll processing status
  const processing = items.some((i) => i.status === 'processing');
  const poll = useCallback(async () => {
    for (const i of ref.current.filter((x) => x.status === 'processing' && x.jobId != null)) {
      try {
        let j;
        try { j = await get(`/api/jobs/${i.jobId}`); } catch { const l = await get('/api/admin/jobs'); const arr = Array.isArray(l) ? l : l.items || l.jobs || []; j = arr.find((x) => x.id === i.jobId); }
        if (!j) continue;
        const st = String(j.state || j.status || '').toLowerCase();
        const patchObj = { jobStatus: st, jobProgress: j.progress };
        if (DONE.includes(st)) patchObj.status = 'done';
        else if (FAIL.includes(st)) { patchObj.status = 'error'; patchObj.error = j.error || 'Processing failed'; }
        upd(i.key, patchObj);
        if (patchObj.status === 'done' && i.trackId && !find(i.key).dirty) {
          getFirst(`/api/admin/tracks/${i.trackId}`, `/api/tracks/${i.trackId}`).then((t) => { if (!find(i.key)?.dirty) upd(i.key, { meta: metaFromTrack(t.track || t) }); }).catch(() => {});
        }
      } catch { /* retry next tick */ }
    }
  }, [upd]);
  usePoll(poll, 2000, processing);
  useEffect(() => { if (processing) poll(); }, [processing]); // eslint-disable-line
  useEffect(() => () => { Object.values(ctrls.current).forEach((a) => a.abort()); }, []);

  const setMeta = (i, p) => upd(i.key, (x) => ({ meta: { ...(x.meta || emptyMeta()), ...p }, dirty: true }));
  const save = async (i) => {
    try { await patch(`/api/admin/tracks/${i.trackId}`, metaToBody(i.meta)); toast('Saved', 'success'); } catch (e) { toastError(e); }
  };
  const publish = async (i) => {
    try { await post(`/api/admin/tracks/${i.trackId}/publish`); upd(i.key, { published: true }); toast('Published', 'success'); } catch (e) { toastError(e); }
  };
  const cover = async (i, e) => {
    const f = e.target.files[0]; if (!f) return;
    try { await uploadTrackCover(i.trackId, f); upd(i.key, { coverName: f.name }); toast('Cover uploaded', 'success'); } catch (er) { toastError(er); } finally { e.target.value = ''; }
  };

  const withTrack = items.filter((i) => i.trackId && (i.status === 'done' || i.status === 'processing'));
  const applyAll = async () => {
    setBusy(true);
    const body = metaToBody(bulk, { skipEmpty: true });
    let ok = 0;
    for (const i of withTrack) {
      try { await patch(`/api/admin/tracks/${i.trackId}`, body); ok++; } catch (e) { toastError(e); }
    }
    withTrack.forEach((i) => upd(i.key, (x) => ({ meta: { ...(x.meta || emptyMeta()), ...Object.fromEntries(Object.entries(bulk).filter(([, v]) => v !== '' && v !== false)) } })));
    setBusy(false);
    toast(`Applied to ${ok} of ${withTrack.length} files`, ok ? 'success' : 'error');
  };
  const publishAll = async () => {
    setBusy(true);
    let ok = 0;
    for (const i of withTrack.filter((x) => x.status === 'done' && !x.published)) {
      try { await post(`/api/admin/tracks/${i.trackId}/publish`); upd(i.key, { published: true }); ok++; } catch (e) { toastError(e); }
    }
    setBusy(false);
    toast(`Published ${ok} tracks`, 'success');
  };
  const importFolder = async (e) => {
    e.preventDefault();
    if (!folder.trim()) return;
    try { const r = await post('/api/admin/import-folder', { path: folder.trim() }); toast(r && (r.message || r.queued != null) ? `Import started${r.queued != null ? `: ${r.queued} files queued` : ''}` : 'Import started', 'success'); setFolder(''); } catch (er) { toastError(er); }
  };

  const onDrop = (e) => { e.preventDefault(); setOver(false); addFiles(e.dataTransfer.files); };

  return (
    <div>
      <PageTitle title="Upload" />
      <div
        className={`dropzone ${over ? 'over' : ''}`} data-testid="upload-dropzone" style={{ cursor: 'pointer' }}
        onClick={() => inputRef.current.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}
      >
        <Icon name="upload" size={36} />
        <p style={{ margin: '8px 0 0' }}><strong>Drop audio files here</strong> or <button type="button" className="btn btn-sm" onClick={(e) => { e.stopPropagation(); inputRef.current.click(); }}>Choose files</button></p>
        <p className="muted" style={{ margin: '4px 0 0', fontSize: 12 }}>Uploads are chunked and resumable. If a transfer is interrupted, add the same file again to continue where it stopped.</p>
        <input ref={inputRef} type="file" multiple accept="audio/*,.flac,.m4a,.opus,.ogg,.wav,.mp3,.aac" className="sr-only" tabIndex={-1} aria-label="Choose audio files" data-testid="upload-file-input"
          onChange={(e) => { addFiles(e.target.files); e.target.value = ''; }} onClick={(e) => e.stopPropagation()} />
      </div>

      <div className="adm-two" style={{ marginTop: 16 }}>
        <form className="card" onSubmit={importFolder}>
          <h3 style={{ marginBottom: 8 }}>Import folder</h3>
          <Field label="Server folder path" hint="A folder on the server that contains audio files"><input className="input" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="/music/incoming" data-testid="import-folder-input" /></Field>
          <button className="btn btn-primary" type="submit" disabled={!folder.trim()}>Import folder</button>
        </form>
      </div>

      <h3 className="h-sec">Files {items.length > 0 && <span className="muted" style={{ fontWeight: 400, fontSize: 14 }}>({items.length})</span>}</h3>
      {!items.length && <p className="muted">No files yet. Added files appear here with their progress.</p>}
      <div data-testid="upload-list">
        {items.map((i) => {
          const pct = i.file.size ? Math.round((i.sent / i.file.size) * 100) : 100;
          return (
            <section className="card up-file" key={i.key} aria-label={i.file.name}>
              <div className="up-file-head">
                <span className="up-file-name">{i.file.name}</span>
                <span className="muted">{bytes(i.file.size)}</span>
                <StatusBadge status={i.status === 'uploading' ? 'processing' : i.status} />
                {i.status === 'processing' && <span className="muted">{i.jobStatus || 'queued'}</span>}
                {i.published && <span className="badge ok">published</span>}
                <div className="adm-actions">
                  {i.status === 'uploading' && <button className="btn btn-sm" onClick={() => pause(i)}>Pause</button>}
                  {i.status === 'paused' && <button className="btn btn-sm" onClick={() => resume(i)}>Resume</button>}
                  {i.status === 'error' && !i.trackId && <button className="btn btn-sm" onClick={() => resume(i)}>Retry</button>}
                  {['queued', 'uploading', 'paused', 'error'].includes(i.status) && !i.trackId && <button className="btn btn-sm btn-danger" onClick={() => cancel(i)}>Cancel</button>}
                  {(i.trackId || i.status === 'error') && <button className="btn btn-sm" onClick={() => cancel(i)} aria-label={`Remove ${i.file.name} from list`}>Remove</button>}
                </div>
              </div>
              {['queued', 'uploading', 'paused', 'error'].includes(i.status) && !i.trackId && (
                <div className="progress" role="progressbar" aria-label={`Upload progress for ${i.file.name}`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${pct}%` }} /></div>
              )}
              {i.status === 'processing' && <div className="progress" role="progressbar" aria-label="Processing" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(((i.jobProgress <= 1 ? i.jobProgress * 100 : i.jobProgress) || 0))}><i style={{ width: `${(i.jobProgress <= 1 ? i.jobProgress * 100 : i.jobProgress) || 10}%` }} /></div>}
              {i.status === 'queued' && i.resumed && <p className="muted" style={{ margin: '6px 0 0', fontSize: 12 }}>A previous partial upload was found and will be resumed.</p>}
              {i.error && <p className="adm-err" role="alert" style={{ margin: '6px 0 0' }}>{i.error}</p>}
              {i.trackId && i.meta && (
                <details style={{ marginTop: 10 }}>
                  <summary>Metadata and rights</summary>
                  <MetaForm m={i.meta} set={(p) => setMeta(i, p)} />
                  <div className="row wrap" style={{ marginTop: 12 }}>
                    <label className="btn btn-sm" style={{ cursor: 'pointer' }}>
                      Upload cover<input type="file" accept="image/*" className="sr-only" aria-label={`Cover image for ${i.file.name}`} onChange={(e) => cover(i, e)} />
                    </label>
                    {i.coverName && <span className="muted">{i.coverName}</span>}
                    <span className="spacer" />
                    <button className="btn" onClick={() => save(i)}>Save metadata</button>
                    <button className="btn btn-primary" disabled={i.status !== 'done' || i.published} onClick={() => publish(i)}>Publish</button>
                  </div>
                </details>
              )}
            </section>
          );
        })}
      </div>

      {withTrack.length > 0 && (
        <section className="card" style={{ marginTop: 16 }} aria-label="Apply to all">
          <h3 style={{ marginBottom: 4 }}>Apply to all ({withTrack.length} files)</h3>
          <p className="muted" style={{ marginTop: 0 }}>Only fields you fill in are applied (for example album, artist, year and rights). Title and track number are usually best left blank.</p>
          <MetaForm m={bulk} set={(p) => setBulk((b) => ({ ...b, ...p }))} bulk />
          <div className="row wrap" style={{ marginTop: 12 }}>
            <span className="spacer" />
            <button className="btn" disabled={busy} onClick={applyAll} data-testid="bulk-apply">Apply to all</button>
            <button className="btn btn-primary" disabled={busy} onClick={publishAll}>Publish all finished</button>
          </div>
        </section>
      )}
    </div>
  );
}
