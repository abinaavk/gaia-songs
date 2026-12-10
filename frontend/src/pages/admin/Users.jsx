import React, { useState } from 'react';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { del, patch, post } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { ago } from '../../lib/fmt';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, StatusBadge, toList } from './common';

const abs = (s) => (s && s.startsWith('/') ? `${window.location.origin}${s}` : s);

function Secret({ title, value, link, onClose }) {
  const copy = (t) => navigator.clipboard && navigator.clipboard.writeText(t).then(() => toast('Copied', 'success')).catch(() => {});
  return (
    <div className="adm-secret" role="status" data-testid="secret-box">
      <strong>{title}</strong>
      <p className="muted" style={{ margin: '4px 0 8px' }}>Copy this now. It will not be shown again.</p>
      {value && <code className="adm-code">{value}</code>}
      {link && <code className="adm-code" style={{ marginTop: 6 }}>{link}</code>}
      <div className="row" style={{ marginTop: 8 }}>
        <button className="btn btn-sm" onClick={() => copy(link || value)}>Copy</button>
        <button className="btn btn-sm" onClick={onClose}>Dismiss</button>
      </div>
    </div>
  );
}

export default function Users() {
  const users = useApi('/api/admin/users');
  const invites = useApi('/api/admin/invites');
  const [secret, setSecret] = useState(null);
  const [inv, setInv] = useState({ email: '', role: 'user', note: '' });

  const upd = async (u, body) => { try { await patch(`/api/admin/users/${u.id}`, body); toast('User updated', 'success'); users.reload(); } catch (e) { toastError(e); } };
  const reset = async (u) => {
    try {
      const r = await post(`/api/admin/users/${u.id}/reset-link`);
      const link = r.link || r.url || (r.token ? `${window.location.origin}/reset?token=${r.token}` : '');
      setSecret({ title: `Password reset link for ${u.email}`, link: abs(link), value: link ? '' : JSON.stringify(r) });
    } catch (e) { toastError(e); }
  };
  const createInvite = async (e) => {
    e.preventDefault();
    try {
      const body = { role: inv.role };
      if (inv.email) body.email = inv.email;
      if (inv.note) body.note = inv.note;
      const r = await post('/api/admin/invites', body);
      const code = r.code || r.token || r.invite || (r.invite && r.invite.code) || '';
      const link = r.link || r.url || (code ? `${window.location.origin}/register?invite=${encodeURIComponent(code)}` : '');
      setSecret({ title: 'Invite created', value: code, link: abs(link) });
      setInv({ email: '', role: 'user', note: '' });
      invites.reload();
    } catch (er) { toastError(er); }
  };
  const revoke = async (i) => { try { await del(`/api/admin/invites/${i.id}`); toast('Invite revoked', 'success'); invites.reload(); } catch (e) { toastError(e); } };

  return (
    <div>
      <PageTitle title="Users and invites" />
      {secret && <Secret {...secret} onClose={() => setSecret(null)} />}
      <Async state={users} skeleton={<SkeletonRows n={4} />}>
        {(d) => {
          const items = toList(d, 'users');
          if (!items.length) return <Empty icon="user" title="No users" />;
          return (
            <div className="table-wrap">
              <table className="table" data-testid="users-table">
                <thead><tr><th>User</th><th>Role</th><th>Status</th><th>Last seen</th><th><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>
                  {items.map((u) => {
                    const disabled = !!(u.disabled || u.is_disabled || u.active === false);
                    return (
                      <tr key={u.id}>
                        <td><strong>{u.display_name || u.email}</strong><div className="muted">{u.email}</div></td>
                        <td>
                          <select className="select" aria-label={`Role for ${u.email}`} value={u.role || 'user'} onChange={(e) => upd(u, { role: e.target.value })} style={{ width: 110 }}>
                            <option value="user">user</option><option value="admin">admin</option>
                          </select>
                        </td>
                        <td><StatusBadge status={disabled ? 'disabled' : 'active'} /></td>
                        <td>{ago(u.last_seen || u.last_login || u.last_login_at)}</td>
                        <td><div className="adm-actions">
                          <button className="btn btn-sm" onClick={() => upd(u, { disabled: !disabled })}>{disabled ? 'Enable' : 'Disable'}</button>
                          <button className="btn btn-sm" onClick={() => reset(u)}>Reset link</button>
                        </div></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          );
        }}
      </Async>

      <h3 className="h-sec">Invites</h3>
      <div className="adm-two">
        <form className="card" onSubmit={createInvite}>
          <h4 style={{ marginBottom: 10 }}>Create invite</h4>
          <Field label="Email (optional)"><input className="input" type="email" value={inv.email} onChange={(e) => setInv({ ...inv, email: e.target.value })} /></Field>
          <Field label="Role"><select className="select" value={inv.role} onChange={(e) => setInv({ ...inv, role: e.target.value })}><option value="user">user</option><option value="admin">admin</option></select></Field>
          <Field label="Note (optional)"><input className="input" value={inv.note} onChange={(e) => setInv({ ...inv, note: e.target.value })} /></Field>
          <button className="btn btn-primary" type="submit" data-testid="create-invite">Create invite</button>
        </form>
        <div>
          <Async state={invites} skeleton={<SkeletonRows n={2} />}>
            {(d) => {
              const items = toList(d, 'invites');
              if (!items.length) return <Empty icon="key" title="No active invites" />;
              return (
                <div className="table-wrap"><table className="table">
                  <thead><tr><th>Invite</th><th>Status</th><th>Created</th><th><span className="sr-only">Actions</span></th></tr></thead>
                  <tbody>{items.map((i) => (
                    <tr key={i.id}>
                      <td>{i.email || i.note || (i.code_hint ? `…${i.code_hint}` : `#${i.id}`)}</td>
                      <td><StatusBadge status={i.used_at || i.used ? 'used' : i.status || 'active'} /></td>
                      <td>{ago(i.created_at)}</td>
                      <td><button className="btn btn-sm btn-danger" onClick={() => revoke(i)} aria-label="Revoke invite">Revoke</button></td>
                    </tr>))}
                  </tbody></table></div>
              );
            }}
          </Async>
        </div>
      </div>
    </div>
  );
}
