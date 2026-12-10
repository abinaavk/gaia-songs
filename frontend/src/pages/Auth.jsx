import React, { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { Logo } from '../components/Icon';
import { useStore } from '../lib/store';
import { authStore, loadAuth } from '../lib/stores';
import { post } from '../lib/api';
import { useDocTitle } from '../lib/hooks';

function Shell({ title, children }) {
  return (
    <div className="auth-wrap">
      <main className="auth-card">
        <Logo />
        <h1>{title}</h1>
        {children}
      </main>
    </div>
  );
}

function Field({ id, label, hint, ...rest }) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input id={id} className="input" {...rest} />
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

function GoogleButton({ label }) {
  return <a className="btn btn-block" href="/api/auth/google/start" data-testid="google-btn">{label}</a>;
}

function useRedirect() {
  const loc = useLocation();
  const next = new URLSearchParams(loc.search).get('next');
  return next && next.startsWith('/') && !next.startsWith('//') ? next : '/';
}

export function Login() {
  useDocTitle('Log in');
  const cfg = useStore(authStore, (s) => s.config);
  const user = useStore(authStore, (s) => s.user);
  const nav = useNavigate();
  const next = useRedirect();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to={next} replace />;
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      await post('/api/auth/login', { email: email.trim(), password });
      await loadAuth();
      nav(next, { replace: true });
    } catch (er) { setErr(er.message); } finally { setBusy(false); }
  };
  const canRegister = cfg.registration && cfg.registration !== 'closed' && cfg.registration !== 'off';
  return (
    <Shell title="Log in to Gaia Songs">
      {cfg.setup_needed && <p className="form-error" role="status">No admin exists yet. Create one with <code>python app.py create-admin</code>.</p>}
      {cfg.google && (<><GoogleButton label="Continue with Google" /><div className="divider">or</div></>)}
      <form onSubmit={submit}>
        <Field id="email" label="Email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Field id="password" label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        {err && <div className="form-error" role="alert" data-testid="auth-error">{err}</div>}
        <button className="btn btn-primary btn-block" type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Log in'}</button>
      </form>
      <p className="muted" style={{ marginTop: 16 }}><Link to="/forgot-password">Forgot your password?</Link></p>
      {canRegister && <p className="muted">New here? <Link to="/register">Create an account</Link></p>}
    </Shell>
  );
}

export function Register() {
  useDocTitle('Sign up');
  const cfg = useStore(authStore, (s) => s.config);
  const user = useStore(authStore, (s) => s.user);
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [f, setF] = useState({ email: '', password: '', display_name: '', invite: sp.get('invite') || '' });
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/" replace />;
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      await post('/api/auth/register', { ...f, email: f.email.trim() });
      await loadAuth();
      nav('/', { replace: true });
    } catch (er) { setErr(er.message); } finally { setBusy(false); }
  };
  const closed = cfg.registration === 'closed' || cfg.registration === 'off' || cfg.registration === false;
  return (
    <Shell title="Create your account">
      {closed && <p className="form-error" role="status">Registration is closed. Ask an admin for an invite.</p>}
      {cfg.google && !closed && (<><GoogleButton label="Sign up with Google" /><div className="divider">or</div></>)}
      <form onSubmit={submit}>
        <Field id="name" label="Display name" autoComplete="name" required value={f.display_name} onChange={set('display_name')} />
        <Field id="email" label="Email" type="email" autoComplete="username" required value={f.email} onChange={set('email')} />
        <Field id="password" label="Password" type="password" autoComplete="new-password" minLength={8} required value={f.password} onChange={set('password')} hint="At least 8 characters." />
        {cfg.registration !== 'open' && <Field id="invite" label="Invite code" value={f.invite} onChange={set('invite')} required={cfg.registration === 'invite'} />}
        {err && <div className="form-error" role="alert" data-testid="auth-error">{err}</div>}
        <button className="btn btn-primary btn-block" type="submit" disabled={busy}>{busy ? 'Creating…' : 'Sign up'}</button>
      </form>
      <p className="muted" style={{ marginTop: 16 }}>Already have an account? <Link to="/login">Log in</Link></p>
    </Shell>
  );
}

export function Forgot() {
  useDocTitle('Reset password');
  const [email, setEmail] = useState('');
  const [done, setDone] = useState(false);
  const [err, setErr] = useState('');
  const submit = async (e) => {
    e.preventDefault(); setErr('');
    try { await post('/api/auth/reset/request', { email: email.trim() }); setDone(true); } catch (er) { setErr(er.message); }
  };
  return (
    <Shell title="Reset your password">
      {done ? <p role="status">If that email is registered, a reset link has been sent. Ask an admin if you do not receive one.</p> : (
        <form onSubmit={submit}>
          <Field id="email" label="Email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          {err && <div className="form-error" role="alert">{err}</div>}
          <button className="btn btn-primary btn-block" type="submit">Send reset link</button>
        </form>
      )}
      <p className="muted" style={{ marginTop: 16 }}><Link to="/login">Back to log in</Link></p>
    </Shell>
  );
}

export function ResetPassword() {
  useDocTitle('Choose a new password');
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const [password, setPassword] = useState('');
  const [err, setErr] = useState('');
  const submit = async (e) => {
    e.preventDefault(); setErr('');
    try { await post('/api/auth/reset/confirm', { token: sp.get('token') || '', password }); nav('/login', { replace: true }); } catch (er) { setErr(er.message); }
  };
  return (
    <Shell title="Choose a new password">
      <form onSubmit={submit}>
        <Field id="password" label="New password" type="password" autoComplete="new-password" minLength={8} required value={password} onChange={(e) => setPassword(e.target.value)} />
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary btn-block" type="submit">Save password</button>
      </form>
    </Shell>
  );
}
