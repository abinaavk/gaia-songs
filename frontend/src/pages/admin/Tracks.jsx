import React, { useEffect, useState, useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import Cover from '../../components/Cover';
import { Confirm } from '../../components/Modal';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { get, post, del, qs } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { dur, dateOnly } from '../../lib/fmt';
import { toast, toastError, authStore } from '../../lib/stores';
import { useStore } from '../../lib/store';
import { PageTitle, Field, StatusBadge, Pager, toList, totalOf, nameOf, useDebouncedState } from './common';
import TrackEditModal from './TrackEditModal';

const LIMIT = 50;
const STATUSES = ['', 'published', 'unpublished', 'processing', 'draft', 'failed', 'deleted'];

export default function Tracks() {
  const [sp, setSp] = useSearchParams();
  const [status, setStatus] = useState(() => sp.get('status') || '');
  const [q, setQ, dq] = useDebouncedState('');
  const [offset, setOffset] = useState(0);
  const transcodes = useStore(authStore, (a) => a.config?.transcoding !== false);
  const [sel, setSel] = useState(new Set());
  const [confirm, setConfirm] = useState(null);
  const editId = sp.get('edit');
  const state = useApi(`/api/admin/tracks${qs({ status, q: dq, offset, limit: LIMIT })}`);
  useEffect(() => { setOffset(0); setSel(new Set()); }, [status, dq]);

  const setEdit = (id) => { const n = new URLSearchParams(sp); if (id) n.set('edit', id); else n.delete('edit'); setSp(n, { replace: true }); };
  const run = async (fn, okMsg) => { try { await fn(); toast(okMsg, 'success'); setSel(new Set()); state.reload(); } catch (e) { toastError(e); } };
  const bulk = async (action) => {
    const verb = ({ publish: 'Published', unpublish: 'Unpublished', delete: 'Deleted', restore: 'Restored', reconvert: 'Converting again' })[action] || 'Done';
    try {
      const r = await post('/api/admin/tracks/bulk', { ids: [...sel], action });
      const ok = (r && r.ok ? r.ok.length : sel.size), failed = (r && r.failed) || [];
      if (!failed.length) toast(`${verb}: ${ok} ${ok === 1 ? 'song' : 'songs'}`, 'success');
      else {
        const why = failed.some((f) => f.error === 'rights_required') ? ' Some songs need their rights confirmed first: open Edit on each one.' : ` ${failed[0].message || ''}`;
        toast(`${verb} ${ok} of ${ok + failed.length}.${why}`, 'error');
      }
      setSel(new Set()); state.reload();
    } catch (e) { toastError(e); }
  };
  const DONE_MSG = { publish: 'Published', unpublish: 'Unpublished', reconvert: 'Converting again', restore: 'Restored' };
  const one = async (t, action) => {
    if (action === 'delete') return run(() => del(`/api/admin/tracks/${t.id}`), 'Track deleted');
    try { await post(`/api/admin/tracks/${t.id}/${action}`); toast(DONE_MSG[action] || 'Done', 'success'); state.reload(); } catch (e) {
      if (e.code === 'rights_required') { toast('Confirm the rights for this song, then publish it here.', 'error'); setEdit(t.id); } else toastError(e);
    }
  };

  return (
    <div>
      <PageTitle title="Tracks" />
      <div className="adm-toolbar">
        <Field label="Search"><input className="input" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Title or artist" data-testid="admin-tracks-search" /></Field>
        <Field label="Status">
          <select className="select" value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map((s) => <option key={s} value={s}>{s || 'All'}</option>)}
          </select>
        </Field>
      </div>
      {sel.size > 0 && (
        <div className="card row wrap" style={{ marginBottom: 12 }} role="region" aria-label="Bulk actions">
          <strong>{sel.size} selected</strong>
          <span className="spacer" />
          <button className="btn btn-sm" onClick={() => bulk('publish')}>Publish</button>
          <button className="btn btn-sm" onClick={() => bulk('unpublish')}>Unpublish</button>
          {transcodes && <button className="btn btn-sm" onClick={() => bulk('reconvert')}>Reconvert</button>}
          <button className="btn btn-sm" onClick={() => bulk('restore')}>Restore</button>
          <button className="btn btn-sm btn-danger" onClick={() => setConfirm({ title: 'Delete tracks', message: `Delete ${sel.size} selected tracks?`, fn: () => bulk('delete') })}>Delete</button>
        </div>
      )}
      <Async state={state} skeleton={<SkeletonRows />}>
        {(d) => {
          const items = toList(d, 'tracks');
          if (!items.length) return <Empty icon="library" title="No tracks found">Try a different search or upload some music.</Empty>;
          const all = items.every((t) => sel.has(t.id));
          return (
            <>
              <div className="table-wrap">
                <table className="table" data-testid="admin-tracks-table">
                  <thead><tr>
                    <th><input type="checkbox" aria-label="Select all tracks on this page" checked={all} onChange={(e) => setSel(e.target.checked ? new Set(items.map((t) => t.id)) : new Set())} /></th>
                    <th>Track</th><th>Album</th><th>Status</th><th>Length</th><th>Added</th><th><span className="sr-only">Actions</span></th>
                  </tr></thead>
                  <tbody>
                    {items.map((t) => (
                      <tr key={t.id}>
                        <td><input type="checkbox" aria-label={`Select ${t.title}`} checked={sel.has(t.id)} onChange={(e) => setSel((s) => { const n = new Set(s); e.target.checked ? n.add(t.id) : n.delete(t.id); return n; })} /></td>
                        <td>
                          <div className="row">
                            <div className="adm-thumb"><Cover id={t.cover_id} color={t.color} size={96} label={t.title} /></div>
                            <div style={{ minWidth: 0 }}><div style={{ fontWeight: 600 }}>{t.title}</div><div className="muted">{nameOf(t.artist) || (t.artists || []).map(nameOf).join(', ')}</div></div>
                          </div>
                        </td>
                        <td>{nameOf(t.album)}</td>
                        <td><StatusBadge status={t.status} /></td>
                        <td>{dur(t.duration_ms)}</td>
                        <td>{dateOnly(t.created_at)}</td>
                        <td>
                          <div className="adm-actions">
                            <button className="btn btn-sm" onClick={() => setEdit(t.id)} aria-label={`Edit ${t.title}`}>Edit</button>
                            {t.status === 'published'
                              ? <button className="btn btn-sm" onClick={() => one(t, 'unpublish')}>Unpublish</button>
                              : t.status === 'deleted'
                                ? <button className="btn btn-sm" onClick={() => one(t, 'restore')}>Restore</button>
                                : <button className="btn btn-sm" onClick={() => one(t, 'publish')}>Publish</button>}
                            {transcodes && <button className="btn btn-sm" onClick={() => one(t, 'reconvert')}>Reconvert</button>}
                            <button className="btn btn-sm btn-danger" aria-label={`Delete ${t.title}`} onClick={() => setConfirm({ title: 'Delete track', message: `Delete "${t.title}"?`, fn: () => one(t, 'delete') })}>Delete</button>
                          </div>
                        </td>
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
      {editId && <TrackEditModal trackId={editId} onClose={() => setEdit(null)} onSaved={state.reload} />}
      {confirm && <Confirm danger confirmLabel="Delete" title={confirm.title} message={confirm.message} onConfirm={confirm.fn} onClose={() => setConfirm(null)} />}
    </div>
  );
}
