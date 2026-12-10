import React, { useCallback, useEffect, useRef, useState } from 'react';
import Icon from '../components/Icon';
import { Empty, ErrorState, SkeletonRows } from '../components/States';
import { api, get } from '../lib/api';
import { useDocTitle } from '../lib/hooks';
import { ago, bytes } from '../lib/fmt';
import { toast, toastError } from '../lib/stores';
import { Check, Field, LICENCES, StatusBadge, splitList, numOrNull, usePoll } from './admin/common';

const blank = { title: '', artist: '', album: '', year: '', genres: '', explicit: false, owns: false, licence: 'CC BY', licence_other: '', credit_text: '', source_url: '' };

export default function Contribute() {
  useDocTitle('Contribute');
  const [file, setFile] = useState(null);
  const [m, setM] = useState(blank);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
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

  const pick = (fl) => {
    if (!fl) return;
    setFile(fl);
    if (!m.title) set({ title: fl.name.replace(/\.[^.]+$/, '') });
  };

  const submit = async (e) => {
    e.preventDefault();
    setFormErr('');
    if (!file) { setFormErr('Choose an audio file first.'); return; }
    if (!m.title.trim() || !m.artist.trim()) { setFormErr('Title and artist are required.'); return; }
    if (!m.owns) { setFormErr('Please confirm that you own or have permission to share this track.'); return; }
    const metadata = {
      title: m.title.trim(), artist: m.artist.trim(), album: m.album.trim(), year: numOrNull(m.year), genres: splitList(m.genres), explicit: m.explicit,
      rights: { confirmed: true, licence: m.licence === 'Other' ? (m.licence_other || 'Other') : m.licence, credit_text: m.credit_text, source_url: m.source_url },
      rights_confirmed: true, licence: m.licence === 'Other' ? (m.licence_other || 'Other') : m.licence, credit_text: m.credit_text, source_url: m.source_url,
    };
    const form = new FormData();
    form.append('file', file);
    form.append('metadata', JSON.stringify(metadata));
    setBusy(true);
    try {
      await api('/api/contribute', { method: 'POST', form });
      toast('Thanks. Your track was submitted for review.', 'success');
      setFile(null); setM(blank);
      await load();
    } catch (er) { setFormErr(er.message); toastError(er); } finally { setBusy(false); }
  };

  return (
    <div className="page" style={{ maxWidth: 1000 }}>
      <h1 className="h-page">Contribute a track</h1>
      <p className="muted" style={{ marginTop: -8 }}>Share music with everyone on this server. An admin reviews each submission before it is published.</p>
      <form className="card" onSubmit={submit} noValidate data-testid="contribute-form">
        <div
          className={`dropzone ${over ? 'over' : ''}`} style={{ padding: 24, marginBottom: 16, cursor: 'pointer' }}
          onClick={() => inputRef.current.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files[0]); }}
        >
          <Icon name="upload" size={30} />
          <p style={{ margin: '6px 0 0' }}>{file ? <strong>{file.name} ({bytes(file.size)})</strong> : <><strong>Drop an audio file</strong> or <button type="button" className="btn btn-sm" onClick={(e) => { e.stopPropagation(); inputRef.current.click(); }}>Choose a file</button></>}</p>
          <input ref={inputRef} type="file" accept="audio/*,.flac,.m4a,.opus,.ogg,.wav,.mp3,.aac" className="sr-only" tabIndex={-1} aria-label="Audio file" data-testid="contribute-file-input"
            onChange={(e) => pick(e.target.files[0])} onClick={(e) => e.stopPropagation()} />
        </div>
        <div className="form-grid">
          <Field label="Title (required)"><input className="input" required {...f('title')} /></Field>
          <Field label="Artist (required)"><input className="input" required {...f('artist')} /></Field>
          <Field label="Album"><input className="input" {...f('album')} /></Field>
          <Field label="Year"><input className="input" type="number" min="0" max="2100" {...f('year')} /></Field>
          <Field label="Genres" hint="Comma separated"><input className="input" {...f('genres')} /></Field>
        </div>
        <Check label="Explicit content" checked={m.explicit} onChange={(v) => set({ explicit: v })} />
        <fieldset className="adm-rights">
          <legend>Rights</legend>
          <div className="form-grid">
            <Field label="Licence"><select className="select" {...f('licence')}>{LICENCES.map((l) => <option key={l}>{l}</option>)}</select></Field>
            {m.licence === 'Other' && <Field label="Licence (describe)"><input className="input" {...f('licence_other')} /></Field>}
            <Field label="Credit text" hint="How you want to be credited"><input className="input" {...f('credit_text')} /></Field>
            <Field label="Source URL"><input className="input" type="url" placeholder="https://" {...f('source_url')} /></Field>
          </div>
          <Check label="I own or have permission to share this" checked={m.owns} onChange={(v) => set({ owns: v })} testid="contribute-rights" />
        </fieldset>
        {formErr && <p className="adm-err" role="alert" style={{ marginTop: 12 }}>{formErr}</p>}
        <div className="row" style={{ marginTop: 16 }}>
          <span className="spacer" />
          <button className="btn btn-primary" type="submit" disabled={busy} data-testid="contribute-submit">{busy ? 'Uploading…' : 'Submit for review'}</button>
        </div>
      </form>

      <h2 className="h-sec">My submissions</h2>
      {err && !mine && <ErrorState error={err} onRetry={load} />}
      {!err && !mine && <SkeletonRows n={3} />}
      {mine && !mine.length && <Empty icon="upload" title="No submissions yet">Tracks you submit will show up here with their review status.</Empty>}
      {mine && mine.length > 0 && (
        <div className="table-wrap">
          <table className="table" data-testid="my-submissions">
            <thead><tr><th>Title</th><th>Artist</th><th>Status</th><th>Note</th><th>Submitted</th></tr></thead>
            <tbody>{mine.map((s) => (
              <tr key={s.id}>
                <td><strong>{s.title}</strong></td><td>{typeof s.artist === 'object' && s.artist ? s.artist.name : s.artist}</td>
                <td><StatusBadge status={s.status} /></td><td className="muted">{s.note}</td><td>{ago(s.created_at)}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}
