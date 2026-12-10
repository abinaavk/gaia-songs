import React, { useState } from 'react';
import { useStore } from '../lib/store';
import { authStore, refreshMe, logout, toast, toastError } from '../lib/stores';
import { api, patch, post, del, coverUrl } from '../lib/api';
import { useApi, useDocTitle } from '../lib/hooks';
import { ago } from '../lib/fmt';
import Icon from '../components/Icon';
import Modal from '../components/Modal';
import { Async, Skeleton } from '../components/States';
import './pages.css';

function Section({ id, title, children }) {
  return (
    <section className="card set-section" aria-labelledby={`acc-${id}`}>
      <h2 className="h-sec" id={`acc-${id}`} style={{ marginTop: 0 }}>{title}</h2>
      {children}
    </section>
  );
}

function Profile({ user }) {
  const [name, setName] = useState(user.display_name || '');
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState(false);
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    try { await patch('/api/me', { display_name: name.trim() }); await refreshMe(); toast('Name saved', 'success'); } catch (err) { toastError(err); } finally { setBusy(false); }
  };
  const upload = async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f);
    setBusy(true);
    try { await api('/api/me/avatar', { method: 'POST', form }); setBad(false); await refreshMe(); toast('Photo updated', 'success'); } catch (err) { toastError(err); } finally { setBusy(false); }
  };
  const initial = (user.display_name || user.email || '?').trim().charAt(0).toUpperCase();
  return (
    <Section id="profile" title="Profile">
      <div className="row wrap" style={{ alignItems: 'flex-start', gap: 24 }}>
        <div className="avatar-col">
          <div className="avatar" data-testid="account-avatar">
            {user.avatar_id && !bad
              ? <img src={coverUrl(user.avatar_id, 300)} alt="Your profile photo" onError={() => setBad(true)} />
              : <span aria-hidden="true">{initial}</span>}
          </div>
          <label className="btn btn-sm file-btn">
            <Icon name="upload" size={14} /> Change photo
            <input type="file" accept="image/*" onChange={upload} disabled={busy} data-testid="account-avatar-input" />
          </label>
        </div>
        <form onSubmit={save} style={{ flex: 1, minWidth: 240, maxWidth: 420 }}>
          <label className="field">Display name
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required data-testid="account-name" autoComplete="name" />
          </label>
          <p className="muted small" style={{ marginTop: 0 }}>Signed in as {user.email}</p>
          <button className="btn btn-primary" disabled={busy || !name.trim() || name.trim() === user.display_name} data-testid="account-save-name">Save name</button>
        </form>
      </div>
    </Section>
  );
}

function PasswordForm({ user }) {
  const has = user.has_password !== false;
  const [cur, setCur] = useState('');
  const [nw, setNw] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const submit = async (e) => {
    e.preventDefault();
    setErr('');
    if (nw.length < 8) return setErr('Use at least 8 characters.');
    if (nw !== again) return setErr('The new passwords do not match.');
    setBusy(true);
    try {
      await post('/api/me/password', has ? { current: cur, new: nw } : { new: nw });
      setCur(''); setNw(''); setAgain('');
      await refreshMe();
      toast(has ? 'Password changed' : 'Password set', 'success');
    } catch (e2) { setErr(e2.message); } finally { setBusy(false); }
  };
  return (
    <Section id="password" title={has ? 'Change password' : 'Set a password'}>
      <form onSubmit={submit} style={{ maxWidth: 420 }} data-testid="account-password-form">
        {!has && <p className="muted" style={{ marginTop: 0 }}>You signed up with Google. Set a password to also sign in with your email.</p>}
        {has && <label className="field">Current password<input className="input" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} required /></label>}
        <label className="field">New password<input className="input" type="password" autoComplete="new-password" value={nw} onChange={(e) => setNw(e.target.value)} required minLength={8} /></label>
        <label className="field">Repeat new password<input className="input" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required /></label>
        {err && <p role="alert" style={{ color: 'var(--danger)' }}>{err}</p>}
        <button className="btn btn-primary" disabled={busy}>{has ? 'Change password' : 'Set password'}</button>
      </form>
    </Section>
  );
}

function GoogleLink({ user }) {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const link = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try { await post('/api/auth/google/link', { password: pw }); window.location.href = '/api/auth/google/start'; } catch (e2) { setErr(e2.message); setBusy(false); }
  };
  return (
    <Section id="google" title="Google sign-in">
      {user.google_linked ? <p data-testid="account-google-linked"><Icon name="check" size={16} /> Your Google account is linked.</p> : (
        <>
          <p className="muted" style={{ marginTop: 0 }}>Link a Google account to sign in with one click.</p>
          <button className="btn" onClick={() => setOpen(true)} data-testid="account-google-link">Link Google account</button>
        </>
      )}
      {open && (
        <Modal title="Link Google account" onClose={() => setOpen(false)}>
          <form onSubmit={link}>
            <label className="field">Confirm your password<input className="input" type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required={user.has_password !== false} /></label>
            {err && <p role="alert" style={{ color: 'var(--danger)' }}>{err}</p>}
            <div className="row" style={{ justifyContent: 'flex-end' }}>
              <button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button>
              <button className="btn btn-primary" disabled={busy}>Continue to Google</button>
            </div>
          </form>
        </Modal>
      )}
    </Section>
  );
}

function Sessions() {
  const state = useApi('/api/me/sessions');
  const [busy, setBusy] = useState(false);
  const off = async (id) => {
    try { await del(`/api/me/sessions/${id}`); toast('Device signed out', 'success'); state.reload(); } catch (e) { toastError(e); }
  };
  const all = async () => {
    setBusy(true);
    try { await post('/api/auth/logout-all'); await logout(); } catch (e) { toastError(e); setBusy(false); }
  };
  return (
    <Section id="sessions" title="Devices and sessions">
      <Async state={state} skeleton={<Skeleton h={48} r={8} />}>
        {(data) => {
          const list = Array.isArray(data) ? data : (data && (data.sessions || data.items)) || [];
          return (
            <ul className="dl-list" data-testid="account-sessions">
              {list.map((s) => (
                <li key={s.id} className="dl-item">
                  <Icon name="laptop" />
                  <span className="dl-t ell"><b>{s.device_name || 'Unknown device'}</b>{s.current && <span className="badge ok" style={{ marginLeft: 8 }}>This device</span>}
                    <span className="muted small" style={{ display: 'block' }}>Last active {ago(s.last_seen)}</span></span>
                  {!s.current && <button className="btn btn-sm" onClick={() => off(s.id)} aria-label={`Sign out ${s.device_name || 'device'}`}>Sign out</button>}
                </li>
              ))}
            </ul>
          );
        }}
      </Async>
      <div className="row" style={{ marginTop: 12 }}>
        <button className="btn" onClick={all} disabled={busy} data-testid="account-logout-all">Sign out everywhere</button>
      </div>
    </Section>
  );
}

function DeleteAccount({ user }) {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const go = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try { await del('/api/me', { password: pw }); window.location.href = '/'; } catch (e2) { setErr(e2.message); setBusy(false); }
  };
  return (
    <Section id="delete" title="Delete account">
      <p className="muted" style={{ marginTop: 0 }}>This permanently deletes your account, playlists, likes and history. It cannot be undone.</p>
      <button className="btn btn-danger" onClick={() => { setOpen(true); setPw(''); setErr(''); }} data-testid="account-delete">Delete my account</button>
      {open && (
        <Modal title="Delete account" onClose={() => setOpen(false)}>
          <form onSubmit={go}>
            <p>Are you sure you want to delete <b>{user.email}</b>? {user.has_password !== false ? 'Enter your password to confirm.' : ''}</p>
            <label className="field">Password<input className="input" type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required={user.has_password !== false} data-testid="account-delete-password" /></label>
            {err && <p role="alert" style={{ color: 'var(--danger)' }}>{err}</p>}
            <div className="row" style={{ justifyContent: 'flex-end' }}>
              <button type="button" className="btn" onClick={() => setOpen(false)}>Cancel</button>
              <button className="btn btn-danger" disabled={busy}>Delete forever</button>
            </div>
          </form>
        </Modal>
      )}
    </Section>
  );
}

export default function Account() {
  useDocTitle('Account');
  const user = useStore(authStore, (s) => s.user);
  const google = useStore(authStore, (s) => s.config.google);
  if (!user) return <div className="page"><Skeleton h={200} r={8} /></div>;
  return (
    <div className="page account-page">
      <h1 className="h-page">Account</h1>
      <Profile user={user} />
      <PasswordForm user={user} />
      {google && <GoogleLink user={user} />}
      <Sessions />
      <DeleteAccount user={user} />
    </div>
  );
}
