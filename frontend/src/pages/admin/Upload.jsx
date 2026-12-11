import React, { useCallback, useEffect, useRef, useState } from 'react';
import Icon from '../../components/Icon';
import { get, post, patch } from '../../lib/api';
import { bytes } from '../../lib/fmt';
import { toast, toastError, announce } from '../../lib/stores';
import { PageTitle, Field, Check, StatusBadge, MetaForm, LICENCES, emptyMeta, metaFromTrack, metaToBody, getFirst, usePoll } from './common';
import { uploadTrackCover } from './TrackEditModal';
import { AUDIO_ACCEPT, cancelUpload, checkFile, fetchLimits, forgetFile, resumeStore, sendFile, useUploadGuard } from '../../lib/upload';

const CONCURRENCY = 2;
const BASE = '/api/admin/uploads';
const DONE = ['done', 'complete', 'completed', 'succeeded', 'success', 'ready', 'finished'];
const FAIL = ['failed', 'error', 'cancelled', 'canceled'];
let seq = 1;

function jobPct(i) {
  const p = i.jobProgress;
  if (p == null) return 0;
  return Math.round(p <= 1 ? p * 100 : p);
}

function stageText(i) {
  if (i.jobStatus === 'queued' || !i.jobStatus) return i.attempts > 0 ? 'Waiting to try again' : 'Waiting to start';
  const pct = jobPct(i);
  return `${i.jobStage || 'Processing'}${pct ? ` · ${pct}%` : ''}`;
}

export default function Upload() {
  const [items, setItems] = useState([]);
  const ref = useRef([]);
  const ctrls = useRef({});
  const [over, setOver] = useState(false);
  const inputRef = useRef(null);
  const [bulk, setBulk] = useState(() => { try { return { ...emptyMeta(), ...JSON.parse(localStorage.getItem('gs.upload.batch') || '{}') }; } catch { return emptyMeta(); } });
  const [autoPub, setAutoPub] = useState(() => localStorage.getItem('gs.upload.autopub') !== '0');
  const batchRef = useRef({ bulk, autoPub });
  batchRef.current = { bulk, autoPub };
  useEffect(() => {
    const keep = { licence: bulk.licence, licence_other: bulk.licence_other, credit_text: bulk.credit_text, rights_holder: bulk.rights_holder, rights_confirmed: bulk.rights_confirmed };
    try { localStorage.setItem('gs.upload.batch', JSON.stringify(keep)); localStorage.setItem('gs.upload.autopub', autoPub ? '1' : '0'); } catch { /* ignore */ }
  }, [bulk, autoPub]);
  const willPublish = autoPub && bulk.rights_confirmed;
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
      upd(key, { error: null });
      const id = await sendFile(file, {
        base: BASE, signal: ac.signal,
        onUploadId: (uploadId) => upd(key, { uploadId }),
        onProgress: (sent) => upd(key, { sent }),
      });
      const { bulk: b, autoPub: ap } = batchRef.current;
      const body = { ...metaToBody(b, { skipEmpty: true }), publish: !!(ap && b.rights_confirmed) };
      const r = await post(`${BASE}/${id}/complete`, body, { signal: ac.signal });
      forgetFile(file);
      upd(key, { status: 'processing', sent: file.size, jobId: r.job_id, trackId: r.track_id, jobStatus: 'queued', autoPublish: body.publish, meta: { ...emptyMeta(), title: file.name.replace(/\.[^.]+$/, '') } });
      announce(`${file.name} uploaded, processing`);
    } catch (e) {
      if (e.name === 'AbortError') return;
      if (e.status === 409 && e.code === 'duplicate') forgetFile(file);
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

  const addFiles = async (list) => {
    const files = [...list];
    if (!files.length) return;
    const limits = await fetchLimits();
    const fresh = files.map((file) => {
      const bad = checkFile(file, limits);
      return { key: `f${seq++}`, file, status: bad ? 'error' : 'queued', error: bad, rejected: !!bad, sent: 0, resumed: !bad && !!resumeStore.get(file), meta: null, dirty: false };
    });
    ref.current = [...ref.current, ...fresh];
    setItems(ref.current);
    pump();
  };

  const pause = (i) => { ctrls.current[i.key]?.abort(); upd(i.key, { status: 'paused' }); setTimeout(pump, 0); };
  const resume = (i) => { upd(i.key, { status: 'queued', error: null }); pump(); };
  const cancel = async (i) => {
    ctrls.current[i.key]?.abort();
    if (!i.trackId && ['uploading', 'paused', 'error', 'queued'].includes(i.status)) await cancelUpload(i.file, i.uploadId || resumeStore.get(i.file), BASE);
    else forgetFile(i.file);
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
        const patchObj = { jobStatus: st, jobProgress: j.progress, jobStage: j.stage, stalled: !!j.stalled, attempts: j.attempts };
        if (DONE.includes(st)) { patchObj.status = 'done'; if (j.result && j.result.status === 'published') patchObj.published = true; }
        else if (FAIL.includes(st)) { patchObj.status = 'error'; patchObj.error = j.error || 'Processing failed'; patchObj.jobFailed = true; }
        upd(i.key, patchObj);
        if (patchObj.status === 'done' && !patchObj.published) autoPublish(i.key);
        if (patchObj.status === 'done' && i.trackId && !find(i.key).dirty) {
          getFirst(`/api/admin/tracks/${i.trackId}`, `/api/tracks/${i.trackId}`).then((t) => { if (!find(i.key)?.dirty) upd(i.key, { meta: metaFromTrack(t.track || t) }); }).catch(() => {});
        }
      } catch { /* retry next tick */ }
    }
  }, [upd]);
  usePoll(poll, 2000, processing);
  useEffect(() => { if (processing) poll(); }, [processing]); // eslint-disable-line
  useEffect(() => () => { Object.values(ctrls.current).forEach((a) => a.abort()); }, []);
  useUploadGuard(items.some((i) => i.status === 'uploading' || i.status === 'queued'));

  const setMeta = (i, p) => upd(i.key, (x) => ({ meta: { ...(x.meta || emptyMeta()), ...p }, dirty: true }));
  const save = async (i) => {
    try { await patch(`/api/admin/tracks/${i.trackId}`, metaToBody(i.meta)); toast('Saved', 'success'); } catch (e) { toastError(e); }
  };
  // Publishing needs confirmed rights. Use the file's own answer if it was edited, else the batch answer.
  const rightsFor = (i) => {
    const m = i.dirty && i.meta ? i.meta : batchRef.current.bulk;
    return { licence: m.licence === 'Other' ? (m.licence_other || 'Other') : m.licence, credit_text: m.credit_text, rights_holder: m.rights_holder, rights_confirmed: !!m.rights_confirmed };
  };
  const publishOne = async (i) => {
    const r = rightsFor(i);
    if (!r.rights_confirmed) { const e = new Error('Tick the box that confirms you have the rights to publish this song.'); e.code = 'rights_required'; throw e; }
    if (i.dirty && i.meta) await patch(`/api/admin/tracks/${i.trackId}`, metaToBody(i.meta));
    await post(`/api/admin/tracks/${i.trackId}/publish`, r);
    upd(i.key, { published: true, dirty: false, error: null });
  };
  // Songs that finish as drafts publish themselves once the rights box is ticked (if "publish when ready" is on).
  const autoPublish = async (key) => {
    const { bulk: b, autoPub: ap } = batchRef.current;
    const i = find(key);
    if (!i || !ap || !b.rights_confirmed || i.published || i.status !== 'done' || i.dirty || i.publishing) return;
    upd(key, { publishing: true });
    try { await publishOne(find(key)); announce(`${i.file.name} published`); } catch (e) { upd(key, { error: e.message }); } finally { upd(key, { publishing: false }); }
  };
  useEffect(() => {
    if (autoPub && bulk.rights_confirmed) ref.current.filter((x) => x.status === 'done' && !x.published).forEach((x) => autoPublish(x.key));
  }, [autoPub, bulk.rights_confirmed]); // eslint-disable-line
  const retryJob = async (i) => {
    try {
      await post(`/api/admin/jobs/${i.jobId}/retry`);
      upd(i.key, { status: 'processing', error: null, jobFailed: false, stalled: false, jobStatus: 'queued', jobStage: null, jobProgress: null });
      toast('Trying again', 'success');
    } catch (e) { toastError(e); }
  };
  const publish = async (i) => {
    try { await publishOne(i); toast('Published', 'success'); } catch (e) { upd(i.key, { error: e.message, open: true }); toastError(e); }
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
    const todo = withTrack.filter((x) => x.status === 'done' && !x.published);
    if (!todo.length) { toast('Nothing to publish yet. Songs can be published once they finish processing.'); return; }
    setBusy(true);
    let ok = 0, firstErr = null;
    for (const i of todo) {
      try { await publishOne(i); ok++; } catch (e) { firstErr = firstErr || e; upd(i.key, { error: e.message }); }
    }
    setBusy(false);
    if (ok === todo.length) toast(`Published ${ok} ${ok === 1 ? 'song' : 'songs'}`, 'success');
    else toast(`Published ${ok} of ${todo.length}. ${firstErr ? firstErr.message : ''}`, 'error');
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
        <p className="muted" style={{ margin: '4px 0 0', fontSize: 12 }}>Add many files at once. Uploads resume after a dropped connection; if you close the page, add the same file again to continue where it stopped.</p>
        <input ref={inputRef} type="file" multiple accept={AUDIO_ACCEPT} className="sr-only" tabIndex={-1} aria-label="Choose audio files" data-testid="upload-file-input"
          onChange={(e) => { addFiles(e.target.files); e.target.value = ''; }} onClick={(e) => e.stopPropagation()} />
      </div>

      <section className={`card up-batch ${autoPub && !bulk.rights_confirmed ? 'warn' : ''}`} aria-label="Details for these uploads" style={{ marginTop: 16 }}>
        <h3 style={{ marginBottom: 4 }}>Details for these uploads</h3>
        <p className="muted" style={{ marginTop: 0 }}>Filled in once, used for every song you add. Leave a field blank to keep what the file says.</p>
        <BatchForm m={bulk} set={(p) => setBulk((b) => ({ ...b, ...p }))} warn={autoPub && !bulk.rights_confirmed} />
        <div className="up-pub">
          <Check label="Publish each song as soon as it is ready" checked={autoPub} onChange={setAutoPub} testid="upload-autopublish" />
          <p className={`muted up-pub-note ${autoPub && !bulk.rights_confirmed ? 'warn' : ''}`} role="status">
            {willPublish ? 'Songs go live for everyone when processing finishes.'
              : autoPub ? 'Tick the rights box above, or songs stay as drafts that only admins can see. Songs that are already finished publish as soon as you tick it.'
                : 'Songs stay as drafts until you publish them.'}
          </p>
        </div>
      </section>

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
                {i.status === 'processing' && <span className="muted up-stage" data-testid="upload-stage">{stageText(i)}</span>}
                {i.status === 'done' && !i.published && <span className="badge">draft</span>}
                {i.published && <span className="badge ok">published</span>}
                <div className="adm-actions">
                  {i.status === 'uploading' && <button className="btn btn-sm" onClick={() => pause(i)}>Pause</button>}
                  {i.status === 'paused' && <button className="btn btn-sm" onClick={() => resume(i)}>Resume</button>}
                  {i.status === 'error' && !i.trackId && !i.rejected && <button className="btn btn-sm" onClick={() => resume(i)}>Retry</button>}
                  {['queued', 'uploading', 'paused', 'error'].includes(i.status) && !i.trackId && !i.rejected && <button className="btn btn-sm btn-danger" onClick={() => cancel(i)}>Cancel</button>}
                  {i.jobId && (i.jobFailed || i.stalled) && <button className="btn btn-sm btn-primary" onClick={() => retryJob(i)}>Try again</button>}
                  {(i.trackId || i.status === 'error') && <button className="btn btn-sm" onClick={() => cancel(i)} aria-label={`Remove ${i.file.name} from list`}>Remove</button>}
                </div>
              </div>
              {['queued', 'uploading', 'paused', 'error'].includes(i.status) && !i.trackId && !i.rejected && (
                <div className="progress" role="progressbar" aria-label={`Upload progress for ${i.file.name}`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${pct}%` }} /></div>
              )}
              {i.status === 'processing' && (
                <div className={`progress ${i.jobStatus === 'running' && i.jobProgress == null ? 'indeterminate' : ''}`} role="progressbar" aria-label={`Processing ${i.file.name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={jobPct(i)}>
                  <i style={{ width: `${Math.max(2, jobPct(i))}%` }} />
                </div>
              )}
              {i.status === 'processing' && i.stalled && (
                <p className="adm-err" role="status" style={{ margin: '6px 0 0' }}>
                  This song has not moved for a few minutes. The server tries again on its own; you can also press Try again. If it keeps happening, the server log says why.
                </p>
              )}
              {i.status === 'done' && !i.published && (
                <p className="muted up-draft-note" style={{ margin: '6px 0 0' }}>
                  {i.publishing ? 'Publishing…' : autoPub
                    ? 'Ready, but still a draft that only admins can see. Tick the rights box above and it publishes itself.'
                    : 'Ready, but still a draft. Press Publish all finished, or publish it from Metadata and rights.'}
                </p>
              )}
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
        <div className="row wrap up-bulk" style={{ marginTop: 16 }} aria-label="Apply to all">
          <span className="muted">{withTrack.length} {withTrack.length === 1 ? 'song' : 'songs'} uploaded</span>
          <span className="spacer" />
          <button className="btn" disabled={busy} onClick={applyAll} data-testid="bulk-apply">Apply details to all</button>
          <button className="btn btn-primary" disabled={busy} onClick={publishAll} data-testid="publish-all">Publish all finished</button>
        </div>
      )}

      <details className="card" style={{ marginTop: 24 }}>
        <summary>Import a folder that is already on the server</summary>
        <form onSubmit={importFolder} style={{ marginTop: 12 }}>
          <Field label="Server folder path" hint="A folder on the server that contains audio files"><input className="input" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="/music/incoming" data-testid="import-folder-input" /></Field>
          <button className="btn btn-primary" type="submit" disabled={!folder.trim()}>Import folder</button>
        </form>
      </details>
    </div>
  );
}

function BatchForm({ m, set, warn }) {
  const f = (k) => ({ value: m[k] ?? '', onChange: (e) => set({ [k]: e.target.value }) });
  return (
    <div className="adm-meta">
      <div className="form-grid">
        <Field label="Artist" hint="Blank: from each file"><input className="input" {...f('artist')} /></Field>
        <Field label="Album" hint="Blank: from each file"><input className="input" {...f('album')} /></Field>
        <Field label="Year"><input className="input" type="number" min="0" max="2100" {...f('year')} /></Field>
        <Field label="Genres" hint="Comma separated"><input className="input" {...f('genres')} /></Field>
        <Field label="Licence">
          <select className="select" {...f('licence')}>
            <option value="">Not specified</option>
            {LICENCES.map((l) => <option key={l} value={l}>{l}</option>)}
          </select>
        </Field>
        {m.licence === 'Other' && <Field label="Licence (free text)"><input className="input" {...f('licence_other')} /></Field>}
        <Field label="Credit"><input className="input" {...f('credit_text')} placeholder="Shown with the song" /></Field>
        <Field label="Rights holder"><input className="input" {...f('rights_holder')} /></Field>
      </div>
      <div className={`up-rights ${warn ? 'warn' : ''}`}>
        <Check label="I confirm we have the rights to publish these songs" checked={m.rights_confirmed} onChange={(v) => set({ rights_confirmed: v })} testid="upload-rights" />
      </div>
    </div>
  );
}
