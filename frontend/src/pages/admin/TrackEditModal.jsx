import React, { useEffect, useState } from 'react';
import Modal from '../../components/Modal';
import Cover from '../../components/Cover';
import { SkeletonRows, ErrorState } from '../../components/States';
import { api, patch, post } from '../../lib/api';
import { toast, toastError } from '../../lib/stores';
import { MetaForm, StatusBadge, getFirst, metaFromTrack, metaToBody } from './common';

export async function uploadTrackCover(trackId, file) {
  let lastErr;
  for (const field of ['file', 'cover']) {
    const form = new FormData();
    form.append(field, file);
    try { return await api(`/api/admin/tracks/${trackId}/cover`, { method: 'POST', form }); } catch (e) { lastErr = e; if (e.status !== 400 && e.status !== 422) throw e; }
  }
  throw lastErr;
}

export default function TrackEditModal({ trackId, onClose, onSaved }) {
  const [track, setTrack] = useState(null);
  const [m, setM] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  const [coverKey, setCoverKey] = useState(0);

  const load = () => {
    setErr(null);
    getFirst(`/api/admin/tracks/${trackId}`, `/api/tracks/${trackId}`)
      .then((t) => { const tr = t.track || t; setTrack(tr); setM(metaFromTrack(tr)); })
      .catch(setErr);
  };
  useEffect(load, [trackId]); // eslint-disable-line

  const set = (p) => setM((x) => ({ ...x, ...p }));
  const save = async () => {
    setBusy(true);
    try {
      await patch(`/api/admin/tracks/${trackId}`, metaToBody(m));
      toast('Track saved', 'success');
      onSaved && onSaved();
      onClose();
    } catch (e) { toastError(e); } finally { setBusy(false); }
  };
  const act = async (a) => {
    setBusy(true);
    try {
      if (a === 'publish') {
        if (!m.rights_confirmed) { toast('Tick the box that confirms you have the rights to publish this song.', 'error'); return; }
        await patch(`/api/admin/tracks/${trackId}`, metaToBody(m));
      }
      await post(`/api/admin/tracks/${trackId}/${a}`);
      toast(({ publish: 'Published', unpublish: 'Unpublished', reconvert: 'Converting again', restore: 'Restored' })[a] || 'Done', 'success');
      onSaved && onSaved(); load();
    } catch (e) { toastError(e); } finally { setBusy(false); }
  };
  const cover = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    setBusy(true);
    try { await uploadTrackCover(trackId, f); toast('Cover updated', 'success'); setCoverKey((k) => k + 1); onSaved && onSaved(); load(); } catch (er) { toastError(er); } finally { setBusy(false); e.target.value = ''; }
  };

  return (
    <Modal wide title={`Edit track${track ? `: ${track.title}` : ''}`} onClose={onClose} footer={m && <>
      {track && (track.status === 'published'
        ? <button className="btn" disabled={busy} onClick={() => act('unpublish')}>Unpublish</button>
        : <button className="btn" disabled={busy} onClick={() => act('publish')}>Publish</button>)}
      <span className="spacer" />
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" disabled={busy} onClick={save} data-testid="track-save">Save changes</button>
    </>}>
      {err && <ErrorState error={err} onRetry={load} />}
      {!err && !m && <SkeletonRows n={5} />}
      {m && (
        <>
          <div className="row wrap" style={{ marginBottom: 16 }}>
            <div style={{ width: 96 }}><Cover key={coverKey} id={track.cover_id} color={track.color} size={96} alt="" label={track.title} /></div>
            <div>
              <StatusBadge status={track.status} />
              <div style={{ marginTop: 8 }}>
                <label className="btn btn-sm" style={{ cursor: 'pointer' }}>
                  Replace cover
                  <input type="file" accept="image/*" className="sr-only" onChange={cover} aria-label="Upload cover image" />
                </label>
              </div>
            </div>
          </div>
          <MetaForm m={m} set={set} />
        </>
      )}
    </Modal>
  );
}
