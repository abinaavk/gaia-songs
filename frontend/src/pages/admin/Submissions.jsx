import React, { useState } from 'react';
import Modal from '../../components/Modal';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { get, patch, post, qs, streamUrl } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { ago } from '../../lib/fmt';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, StatusBadge, MetaForm, toList, nameOf, metaFromTrack, metaToBody } from './common';

export default function Submissions() {
  const [status, setStatus] = useState('pending');
  const [open, setOpen] = useState(null);
  const state = useApi(`/api/admin/submissions${qs({ status })}`);
  return (
    <div>
      <PageTitle title="Submissions" />
      <div className="adm-toolbar">
        <Field label="Status">
          <select className="select" value={status} onChange={(e) => setStatus(e.target.value)}>
            {['', 'pending', 'processing', 'approved', 'rejected', 'failed'].map((s) => <option key={s} value={s}>{s || 'All'}</option>)}
          </select>
        </Field>
      </div>
      <Async state={state} skeleton={<SkeletonRows />}>
        {(d) => {
          const items = toList(d, 'submissions');
          if (!items.length) return <Empty icon="upload" title="No submissions">Nothing is waiting in this view.</Empty>;
          return (
            <div className="table-wrap">
              <table className="table" data-testid="submissions-table">
                <thead><tr><th>Title</th><th>Artist</th><th>Submitted by</th><th>Status</th><th>When</th><th><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>
                  {items.map((s) => (
                    <tr key={s.id}>
                      <td><strong>{s.title || s.track?.title || '(untitled)'}</strong></td>
                      <td>{nameOf(s.artist || s.track?.artist)}</td>
                      <td>{s.user_email || s.user?.email || s.user_name || nameOf(s.user) || s.submitted_by || ''}</td>
                      <td><StatusBadge status={s.status} />{s.note && <div className="muted" style={{ fontSize: 12 }}>{s.note}</div>}</td>
                      <td>{ago(s.created_at)}</td>
                      <td><button className="btn btn-sm" onClick={() => setOpen(s.id)} aria-label={`Review ${s.title || s.track?.title || 'submission'}`}>Review</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }}
      </Async>
      {open && <ReviewModal id={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); state.reload(); }} />}
    </div>
  );
}

function ReviewModal({ id, onClose, onDone }) {
  const state = useApi(`/api/admin/submissions/${id}`);
  const [m, setM] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const sub = state.data && (state.data.submission || state.data);
  const trackId = sub && (sub.track_id || (sub.track && sub.track.id));
  if (sub && !m) {
    const base = sub.metadata && typeof sub.metadata === 'object' ? { ...sub, ...sub.metadata } : sub;
    setM(metaFromTrack({ ...base, ...(sub.track || {}) }));
  }
  const set = (p) => setM((x) => ({ ...x, ...p }));
  const wrap = async (fn, msg) => { setBusy(true); try { await fn(); toast(msg, 'success'); return true; } catch (e) { toastError(e); return false; } finally { setBusy(false); } };
  const save = () => wrap(() => patch(`/api/admin/submissions/${id}`, metaToBody(m)), 'Submission saved');
  const approve = async () => { if (await wrap(async () => { await patch(`/api/admin/submissions/${id}`, metaToBody(m)); await post(`/api/admin/submissions/${id}/approve`); }, 'Approved and published')) onDone(); };
  const reject = async () => { if (await wrap(() => post(`/api/admin/submissions/${id}/reject`, { note }), 'Rejected')) onDone(); };
  const final = sub && ['approved', 'rejected'].includes(sub.status);
  return (
    <Modal wide title="Review submission" onClose={onClose} footer={sub && !final && <>
      <button className="btn" disabled={busy} onClick={save}>Save edits</button>
      <span className="spacer" />
      <button className="btn btn-danger" disabled={busy} onClick={reject}>Reject</button>
      <button className="btn btn-primary" disabled={busy} onClick={approve} data-testid="approve-submission">Approve and publish</button>
    </>}>
      <Async state={state} skeleton={<SkeletonRows n={4} />}>
        {() => (
          <>
            <div className="row wrap" style={{ marginBottom: 12 }}>
              <StatusBadge status={sub.status} />
              {(sub.user_email || sub.user?.email) && <span className="muted">from {sub.user_email || sub.user.email}</span>}
              {sub.note && <span className="muted">Note: {sub.note}</span>}
            </div>
            {trackId ? <audio controls preload="none" src={streamUrl(trackId)} style={{ width: '100%', marginBottom: 12 }} aria-label="Preview submitted track" /> : <p className="muted">No audio preview available yet (still processing?).</p>}
            {m && <MetaForm m={m} set={set} />}
            {!final && <Field label="Rejection note (sent to the contributor)"><textarea className="textarea" value={note} onChange={(e) => setNote(e.target.value)} /></Field>}
          </>
        )}
      </Async>
    </Modal>
  );
}
