import React, { useState } from 'react';
import { Confirm } from '../../components/Modal';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { del, post } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { ago } from '../../lib/fmt';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, Check, toList } from './common';

const SCOPES = ['tracks:read', 'tracks:write', 'playlists:write', 'library:read', 'publish'];

export default function Tokens() {
  const state = useApi('/api/admin/tokens');
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState(['tracks:read']);
  const [secret, setSecret] = useState(null);
  const [confirm, setConfirm] = useState(null);

  const create = async (e) => {
    e.preventDefault();
    try {
      const r = await post('/api/admin/tokens', { name, scopes });
      setSecret(r.token || r.secret || r.value || JSON.stringify(r));
      setName('');
      state.reload();
    } catch (er) { toastError(er); }
  };
  const revoke = async (t) => { try { await del(`/api/admin/tokens/${t.id}`); toast('Token revoked', 'success'); state.reload(); } catch (e) { toastError(e); } };
  const toggle = (s, on) => setScopes((x) => (on ? [...x, s] : x.filter((y) => y !== s)));

  return (
    <div>
      <PageTitle title="API tokens" />
      {secret && (
        <div className="adm-secret" role="status" data-testid="token-secret">
          <strong>New token</strong>
          <p className="muted" style={{ margin: '4px 0 8px' }}>Copy it now. For security it will not be shown again.</p>
          <code className="adm-code">{secret}</code>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn btn-sm" onClick={() => navigator.clipboard && navigator.clipboard.writeText(secret).then(() => toast('Copied', 'success')).catch(() => {})}>Copy</button>
            <button className="btn btn-sm" onClick={() => setSecret(null)}>Dismiss</button>
          </div>
        </div>
      )}
      <form className="card" onSubmit={create} style={{ marginBottom: 20 }}>
        <h3 style={{ marginBottom: 10 }}>Create token</h3>
        <Field label="Name"><input className="input" required value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Upload script" /></Field>
        <fieldset style={{ border: 0, padding: 0, margin: '0 0 12px' }}>
          <legend style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>Scopes</legend>
          <div className="row wrap">{SCOPES.map((s) => <Check key={s} label={s} checked={scopes.includes(s)} onChange={(v) => toggle(s, v)} />)}</div>
        </fieldset>
        <button className="btn btn-primary" type="submit" disabled={!name.trim() || !scopes.length}>Create token</button>
      </form>
      <Async state={state} skeleton={<SkeletonRows n={3} />}>
        {(d) => {
          const items = toList(d, 'tokens');
          if (!items.length) return <Empty icon="key" title="No tokens yet">Tokens let scripts and agents use the /api/v1 API.</Empty>;
          return (
            <div className="table-wrap"><table className="table" data-testid="tokens-table">
              <thead><tr><th>Name</th><th>Scopes</th><th>Created</th><th>Last used</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>{items.map((t) => (
                <tr key={t.id}>
                  <td><strong>{t.name}</strong>{t.prefix && <div className="muted">{t.prefix}…</div>}</td>
                  <td>{(Array.isArray(t.scopes) ? t.scopes : String(t.scopes || '').split(/[ ,]+/)).filter(Boolean).map((s) => <span className="badge" key={s} style={{ marginRight: 4 }}>{s}</span>)}</td>
                  <td>{ago(t.created_at)}</td><td>{t.last_used_at ? ago(t.last_used_at) : 'Never'}</td>
                  <td><button className="btn btn-sm btn-danger" onClick={() => setConfirm(t)} aria-label={`Revoke token ${t.name}`}>Revoke</button></td>
                </tr>))}</tbody></table></div>
          );
        }}
      </Async>
      {confirm && <Confirm danger confirmLabel="Revoke" title="Revoke token" message={`Revoke "${confirm.name}"? Anything using it will stop working.`} onConfirm={() => revoke(confirm)} onClose={() => setConfirm(null)} />}
    </div>
  );
}
