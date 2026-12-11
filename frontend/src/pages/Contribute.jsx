import React, { useCallback, useEffect, useRef, useState } from 'react';
import Icon from '../components/Icon';
import { Empty, ErrorState, SkeletonRows } from '../components/States';
import { get, post } from '../lib/api';
import { useDocTitle } from '../lib/hooks';
import { ago, bytes } from '../lib/fmt';
import { announce, toast } from '../lib/stores';
import { AUDIO_ACCEPT, cancelUpload, checkFile, fetchLimits, forgetFile, resumeStore, sendFile, useUploadGuard } from '../lib/upload';
import { Check, Field, LICENCES, StatusBadge, splitList, numOrNull, usePoll } from './admin/common';

// Several files at once, each sent in resumable chunks as soon as it is added, so by the time the form is
// filled in most of the upload is already done. Title and artist can be left blank: the server then uses
// the tags inside the file (and the file name for the title).
const CONCURRENCY = 2;
const shared0 = { album: '', year: '', genres: '', explicit: false, owns: false, licence: 'CC BY', licence_other: '', credit_text: '', source_url: '' };
const LABEL = { queued: 'waiting', uploading: 'uploading', paused: 'paused', uploaded: 'uploaded', submitting: 'sending', submitted: 'submitted', error: 'failed' };
let seq = 1;

export default function Contribute() {
  useDocTitle('Contribute');
  const [items, setItems] = useState([]);
  const ref = useRef([]);
  const ctrls = useRef({});
  const [m, setM] = useState(shared0);
  const [over, setOver] = useState(false);
  const [formErr, setFormErr] = useState('');
  const [mine, setMine] = useState(null);
  const [err, setErr] = useState(null);
  const inputRef = useRef(null);
  const set = (p) => setM((x) => ({ ...x, ...p }));
  const f = (k) => ({ value: m[k], onChange: (e) => set({ [k]: e.target.value }) });

  const load = useCallback(() => get('/api/contribute/mine').then((d) => { setMine(Array.isArray(d) ? d : d.items || d.submissions || []); setErr(null); }).catch(setErr), []);
  useEffect(() => { load(); }, [load]);
  const anyProcessing = !!mine && mine.some((s) => s.status === 'processing');
  usePoll(load, 5000, anyProcessing);

  const upd = useCallback((key, p) => {
    ref.current = ref.current.map((i) => (i.key === key ? { ...i, ...(typeof p === 'function' ? p(i) : p) } : i));
    setItems(ref.current);
  }, []);
  const find = (key) => ref.current.find((i) => i.key === key);

  const complete = useCallback(async (key) => {
    const it = find(key);
    if (!it || !it.want || !it.uploadId) return;
    upd(key, { status: 'submitting', error: null });
    const body = { ...it.want, title: it.title.trim(), artist: it.artist.trim() };
    try {
      await post(`/api/contribute/uploads/${it.uploadId}/complete`, body);
      forgetFile(it.file);
      upd(key, { status: 'submitted', want: null });
      announce(`${it.file.name} submitted for review`);
      load();
    } catch (e) {
      if (e.status === 409 && e.code === 'incomplete') { upd(key, { status: 'queued' }); pump(); return; }
      const final = e.status === 404 || e.status === 409 || e.status === 415;
      if (final) forgetFile(it.file);
      upd(key, { status: 'error', error: e.message || 'Could not submit this file.', final, want: final ? null : it.want });
    }
  }, []); // eslint-disable-line

  const runUpload = useCallback(async (key) => {
    const it = find(key);
    if (!it) return;
    const ac = new AbortController();
    ctrls.current[key] = ac;
    try {
      upd(key, { error: null });
      await sendFile(it.file, { signal: ac.signal, onUploadId: (uploadId) => upd(key, { uploadId }), onProgress: (sent) => upd(key, { sent }) });
      upd(key, { status: 'uploaded', sent: it.file.size });
      if (find(key)?.want) complete(key);
    } catch (e) {
      if (e.name !== 'AbortError') upd(key, { status: 'error', error: e.message || 'Upload failed', final: [403, 404, 413, 415].includes(e.status) });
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
    const files = [...(list || [])];
    if (!files.length) return;
    setFormErr('');
    const limits = await fetchLimits();
    const fresh = files.map((file) => {
      const bad = checkFile(file, limits);
      return { key: `c${seq++}`, file, status: bad ? 'error' : 'queued', error: bad, final: !!bad, rejected: !!bad, sent: 0, title: '', artist: '', resumed: !bad && !!resumeStore.get(file) };
    });
    ref.current = [...ref.current, ...fresh];
    setItems(ref.current);
    pump();
  };

  const pause = (i) => { ctrls.current[i.key]?.abort(); upd(i.key, { status: 'paused' }); setTimeout(pump, 0); };
  const resume = (key) => {
    const i = find(key);
    if (!i) return;
    const uploaded = !!i.uploadId && i.sent >= i.file.size;
    upd(key, { status: uploaded ? 'uploaded' : 'queued', error: null });
    if (uploaded) { if (i.want) complete(key); } else pump();
  };
  const remove = async (i) => {
    ctrls.current[i.key]?.abort();
    ref.current = ref.current.filter((x) => x.key !== i.key);
    setItems(ref.current);
    if (!['submitted', 'submitting'].includes(i.status) && !i.rejected) await cancelUpload(i.file, i.uploadId);
    pump();
  };
  const clearDone = () => { ref.current = ref.current.filter((x) => x.status !== 'submitted'); setItems(ref.current); };
  useEffect(() => () => { Object.values(ctrls.current).forEach((a) => a.abort()); }, []);
  useUploadGuard(items.some((i) => ['queued', 'uploading', 'submitting'].includes(i.status)));

  const pending = items.filter((i) => !i.rejected && !i.final && !i.want && !['submitted', 'submitting'].includes(i.status));
  const waiting = items.filter((i) => i.want && ['queued', 'uploading', 'paused'].includes(i.status));

  const submit = (e) => {
    e.preventDefault();
    setFormErr('');
    if (!pending.length) { setFormErr(items.length ? 'Every file here is already submitted. Add more files to send them too.' : 'Choose one or more audio files first.'); return; }
    if (!m.owns) { setFormErr('Please confirm that you own or have permission to share these tracks.'); return; }
    const licence = m.licence === 'Other' ? (m.licence_other || 'Other') : m.licence;
    const want = {
      album: m.album.trim(), year: numOrNull(m.year), genres: splitList(m.genres), explicit: m.explicit,
      rights: { confirmed: true, licence, credit_text: m.credit_text, source_url: m.source_url },
    };
    for (const i of pending) {
      upd(i.key, { want });
      if (i.status === 'uploaded') complete(i.key);
      else if (i.status === 'paused' || i.status === 'error') resume(i.key);
    }
    toast(pending.length === 1 ? 'Sending your track for review.' : `Sending ${pending.length} tracks for review.`, 'success');
  };

  const n = pending.length;
  return (
    <div className="page contrib" style={{ maxWidth: 1000 }}>
      <h1 className="h-page">Contribute music</h1>
      <p className="muted" style={{ marginTop: -8 }}>Share music with everyone on this server. An admin reviews each track before it is published.</p>
      <form className="card" onSubmit={submit} noValidate data-testid="contribute-form">
        <div
          className={`dropzone ${over ? 'over' : ''}`} style={{ padding: 24, marginBottom: 16, cursor: 'pointer' }}
          onClick={() => inputRef.current.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); addFiles(e.dataTransfer.files); }}
        >
          <Icon name="upload" size={30} />
          <p style={{ margin: '6px 0 0' }}>
            <strong className="hide-touch">Drop audio files here or </strong>
            <button type="button" className="btn btn-sm" onClick={(e) => { e.stopPropagation(); inputRef.current.click(); }}>Choose songs</button>
          </p>
          <p className="muted" style={{ margin: '6px 0 0', fontSize: 12 }}>MP3, FLAC, WAV, AIFF, M4A, OGG, Opus or AAC. Add several at once. Uploading starts right away and carries on after a dropped connection.</p>
          <input ref={inputRef} type="file" multiple accept={AUDIO_ACCEPT} className="sr-only" tabIndex={-1} aria-label="Audio files" data-testid="contribute-file-input"
            onChange={(e) => { addFiles(e.target.files); e.target.value = ''; }} onClick={(e) => e.stopPropagation()} />
        </div>

        {items.length > 0 && (
          <div className="contrib-files" data-testid="contribute-files">
            {items.map((i) => {
              const pct = i.file.size ? Math.round((i.sent / i.file.size) * 100) : 0;
              const locked = !!i.want || ['submitting', 'submitted'].includes(i.status);
              const label = i.want && ['queued', 'uploading', 'paused', 'uploaded'].includes(i.status) ? 'waiting to send' : LABEL[i.status];
              return (
                <section className="up-file contrib-file" key={i.key} aria-label={i.file.name} data-testid="contribute-file">
                  <div className="up-file-head">
                    <span className="up-file-name">{i.file.name}</span>
                    <span className="muted">{bytes(i.file.size)}</span>
                    <StatusBadge status={label} />
                    <div className="adm-actions">
                      {i.status === 'uploading' && <button type="button" className="btn btn-sm" onClick={() => pause(i)}>Pause</button>}
                      {i.status === 'paused' && <button type="button" className="btn btn-sm" onClick={() => resume(i.key)}>Resume</button>}
                      {i.status === 'error' && !i.final && <button type="button" className="btn btn-sm" onClick={() => resume(i.key)}>Retry</button>}
                      {i.status !== 'submitting' && <button type="button" className="btn btn-sm" onClick={() => remove(i)} aria-label={`Remove ${i.file.name}`}>{i.status === 'submitted' ? 'Hide' : 'Remove'}</button>}
                    </div>
                  </div>
                  {['queued', 'uploading', 'paused'].includes(i.status) && (
                    <div className="progress" role="progressbar" aria-label={`Upload progress for ${i.file.name}`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${pct}%` }} /></div>
                  )}
                  {i.resumed && i.status === 'uploading' && <p className="muted" style={{ margin: '6px 0 0', fontSize: 12 }}>Continuing an earlier upload of this file.</p>}
                  {i.error && <p className="adm-err" role="alert" style={{ margin: '6px 0 0' }}>{i.error}</p>}
                  {!i.rejected && !i.final && i.status !== 'submitted' && (
                    <div className="form-grid contrib-names">
                      <Field label="Title"><input className="input" value={i.title} disabled={locked} placeholder="From the file" aria-label={`Title for ${i.file.name}`} onChange={(e) => upd(i.key, { title: e.target.value })} /></Field>
                      <Field label="Artist"><input className="input" value={i.artist} disabled={locked} placeholder="From the file" aria-label={`Artist for ${i.file.name}`} onChange={(e) => upd(i.key, { artist: e.target.value })} /></Field>
                    </div>
                  )}
                </section>
              );
            })}
            {items.some((i) => i.status === 'submitted') && <button type="button" className="btn btn-sm" onClick={clearDone}>Clear submitted</button>}
          </div>
        )}

        <h2 style={{ margin: '16px 0 4px', fontSize: 15 }}>Details for every file</h2>
        <p className="muted" style={{ margin: '0 0 8px', fontSize: 12 }}>Optional. Anything left blank is read from the file&apos;s own tags.</p>
        <div className="form-grid">
          <Field label="Album"><input className="input" {...f('album')} /></Field>
          <Field label="Year"><input className="input" type="number" inputMode="numeric" min="0" max="2100" {...f('year')} /></Field>
          <Field label="Genres" hint="Comma separated"><input className="input" {...f('genres')} /></Field>
        </div>
        <Check label="Explicit content" checked={m.explicit} onChange={(v) => set({ explicit: v })} />
        <fieldset className="adm-rights">
          <legend>Rights</legend>
          <div className="form-grid">
            <Field label="Licence"><select className="select" {...f('licence')}>{LICENCES.map((l) => <option key={l}>{l}</option>)}</select></Field>
            {m.licence === 'Other' && <Field label="Licence (describe)"><input className="input" {...f('licence_other')} /></Field>}
            <Field label="Credit text" hint="How you want to be credited"><input className="input" {...f('credit_text')} /></Field>
            <Field label="Source URL"><input className="input" type="url" inputMode="url" placeholder="https://" {...f('source_url')} /></Field>
          </div>
          <Check label="I own or have permission to share these tracks" checked={m.owns} onChange={(v) => set({ owns: v })} testid="contribute-rights" />
        </fieldset>
        {formErr && <p className="adm-err" role="alert" style={{ marginTop: 12 }}>{formErr}</p>}
        <div className="row contrib-submit" style={{ marginTop: 16 }}>
          {waiting.length > 0 && <span className="muted" role="status">{waiting.length === 1 ? 'Sends when its upload finishes' : `${waiting.length} send when their uploads finish`}</span>}
          <span className="spacer" />
          <button className="btn btn-primary" type="submit" data-testid="contribute-submit">
            {n > 1 ? `Submit ${n} tracks for review` : 'Submit for review'}
          </button>
        </div>
      </form>

      <h2 className="h-sec">My submissions</h2>
      {err && !mine && <ErrorState error={err} onRetry={load} />}
      {!err && !mine && <SkeletonRows n={3} />}
      {mine && !mine.length && <Empty icon="upload" title="No submissions yet">Tracks you submit will show up here with their review status.</Empty>}
      {mine && mine.length > 0 && (
        <div className="table-wrap">
          <table className="table contrib-table" data-testid="my-submissions">
            <thead><tr><th>Title</th><th>Artist</th><th>Status</th><th>Note</th><th>Submitted</th></tr></thead>
            <tbody>{mine.map((s) => (
              <tr key={s.id}>
                <td data-label="Title"><strong>{s.title}</strong></td><td data-label="Artist">{typeof s.artist === 'object' && s.artist ? s.artist.name : s.artist}</td>
                <td data-label="Status"><StatusBadge status={s.status} /></td><td className="muted" data-label="Note">{s.note}</td><td data-label="Submitted">{ago(s.created_at)}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}
