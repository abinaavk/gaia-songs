import React, { useEffect, useState } from 'react';
import Cover from '../../components/Cover';
import Modal, { Confirm } from '../../components/Modal';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { api, post, patch, del, qs } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, Pager, toList, totalOf, nameOf, useDebouncedState } from './common';

const LIMIT = 50;

// Generic CRUD list for albums / artists. cfg: {title, base, noun, fields:[{key,label,type}], primary, secondary(row), imageEndpoint, merge}
export default function EntityList({ cfg }) {
  const [q, setQ, dq] = useDebouncedState('');
  const [offset, setOffset] = useState(0);
  const [edit, setEdit] = useState(null); // row or {} for new
  const [confirm, setConfirm] = useState(null);
  const [mergeFrom, setMergeFrom] = useState(null);
  const state = useApi(`${cfg.base}${qs({ q: dq, offset, limit: LIMIT })}`);
  useEffect(() => setOffset(0), [dq]);

  const remove = async (r) => { try { await del(`${cfg.base}/${r.id}`); toast(`${cfg.noun} deleted`, 'success'); state.reload(); } catch (e) { toastError(e); } };

  return (
    <div>
      <PageTitle title={cfg.title}><button className="btn btn-primary" onClick={() => setEdit({})}>New {cfg.noun.toLowerCase()}</button></PageTitle>
      <div className="adm-toolbar"><Field label="Search"><input className="input" type="search" value={q} onChange={(e) => setQ(e.target.value)} /></Field></div>
      <Async state={state} skeleton={<SkeletonRows />}>
        {(d) => {
          const items = toList(d, cfg.listKey);
          if (!items.length) return <Empty icon={cfg.icon} title={`No ${cfg.title.toLowerCase()} found`} />;
          return (
            <>
              <div className="table-wrap">
                <table className="table" data-testid={`admin-${cfg.noun.toLowerCase()}-table`}>
                  <thead><tr><th>{cfg.noun}</th>{cfg.cols.map((c) => <th key={c[0]}>{c[1]}</th>)}<th><span className="sr-only">Actions</span></th></tr></thead>
                  <tbody>
                    {items.map((r) => (
                      <tr key={r.id}>
                        <td><div className="row"><div className="adm-thumb"><Cover id={r.cover_id || r.image_id} size={96} round={cfg.round} label={nameOf(r)} /></div><strong>{r[cfg.primary] || '(untitled)'}</strong></div></td>
                        {cfg.cols.map((c) => <td key={c[0]}>{c[2] ? c[2](r) : nameOf(r[c[0]])}</td>)}
                        <td><div className="adm-actions">
                          <button className="btn btn-sm" onClick={() => setEdit(r)} aria-label={`Edit ${r[cfg.primary]}`}>Edit</button>
                          {cfg.merge && <button className="btn btn-sm" onClick={() => setMergeFrom(r)} aria-label={`Merge ${r[cfg.primary]} into another`}>Merge</button>}
                          <button className="btn btn-sm btn-danger" onClick={() => setConfirm(r)} aria-label={`Delete ${r[cfg.primary]}`}>Delete</button>
                        </div></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={offset} limit={LIMIT} total={totalOf(d, items)} onChange={setOffset} />
            </>
          );
        }}
      </Async>
      {edit && <EditModal cfg={cfg} row={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); state.reload(); }} />}
      {mergeFrom && <MergeModal cfg={cfg} row={mergeFrom} onClose={() => setMergeFrom(null)} onDone={() => { setMergeFrom(null); state.reload(); }} />}
      {confirm && <Confirm danger confirmLabel="Delete" title={`Delete ${cfg.noun.toLowerCase()}`} message={`Delete "${confirm[cfg.primary]}"? Tracks are not removed.`} onConfirm={() => remove(confirm)} onClose={() => setConfirm(null)} />}
    </div>
  );
}

function EditModal({ cfg, row, onClose, onSaved }) {
  const isNew = !row.id;
  const [v, setV] = useState(() => Object.fromEntries(cfg.fields.map((f) => [f.key, row[f.key] == null ? '' : nameOf(row[f.key]) || row[f.key]])));
  const [img, setImg] = useState(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    const body = {};
    cfg.fields.forEach((f) => { body[f.key] = f.type === 'number' ? (v[f.key] === '' ? null : Number(v[f.key])) : v[f.key]; });
    try {
      const saved = isNew ? await post(cfg.base, body) : await patch(`${cfg.base}/${row.id}`, body);
      const id = row.id || (saved && (saved.id || (saved[cfg.noun.toLowerCase()] || {}).id));
      if (img && id && cfg.imageEndpoint) {
        let lastErr;
        for (const field of ['file', 'image']) {
          const form = new FormData(); form.append(field, img);
          try { await api(cfg.imageEndpoint(id), { method: 'POST', form }); lastErr = null; break; } catch (er) { lastErr = er; if (er.status !== 400 && er.status !== 422) break; }
        }
        if (lastErr) throw lastErr;
      }
      toast(`${cfg.noun} saved`, 'success');
      onSaved();
    } catch (er) { toastError(er); } finally { setBusy(false); }
  };
  return (
    <Modal title={`${isNew ? 'New' : 'Edit'} ${cfg.noun.toLowerCase()}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" form="entity-form" type="submit" disabled={busy}>Save</button>
    </>}>
      <form id="entity-form" onSubmit={submit}>
        {cfg.fields.map((f) => (
          <Field key={f.key} label={f.label}>
            {f.type === 'textarea'
              ? <textarea className="textarea" value={v[f.key]} onChange={(e) => setV({ ...v, [f.key]: e.target.value })} />
              : <input className="input" type={f.type || 'text'} required={f.required} value={v[f.key]} onChange={(e) => setV({ ...v, [f.key]: e.target.value })} />}
          </Field>
        ))}
        {cfg.imageEndpoint && <Field label="Image"><input type="file" accept="image/*" onChange={(e) => setImg(e.target.files[0] || null)} /></Field>}
      </form>
    </Modal>
  );
}

function MergeModal({ cfg, row, onClose, onDone }) {
  const [q, setQ, dq] = useDebouncedState('');
  const s = useApi(`${cfg.base}${qs({ q: dq, limit: 20 })}`);
  const [target, setTarget] = useState('');
  const list = toList(s.data, cfg.listKey).filter((r) => r.id !== row.id);
  const go = async () => {
    try { await post(`${cfg.base}/${row.id}/merge`, { into_id: Number(target) }); toast('Merged', 'success'); onDone(); } catch (e) { toastError(e); }
  };
  return (
    <Modal title={`Merge "${row[cfg.primary]}"`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn btn-primary" disabled={!target} onClick={go}>Merge into selected</button>
    </>}>
      <p className="muted">All tracks and albums are moved to the {cfg.noun.toLowerCase()} you pick, and this one is removed.</p>
      <Field label="Find target"><input className="input" type="search" value={q} onChange={(e) => setQ(e.target.value)} /></Field>
      <Field label="Merge into">
        <select className="select" value={target} onChange={(e) => setTarget(e.target.value)} size={Math.min(8, Math.max(3, list.length))}>
          {list.map((r) => <option key={r.id} value={r.id}>{r[cfg.primary]}</option>)}
        </select>
      </Field>
    </Modal>
  );
}
