import React, { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import Icon, { Logo } from '../components/Icon';
import { useStore } from '../lib/store';
import { authStore, logout, settingsStore, updateSettings } from '../lib/stores';
import { openMenu } from '../components/ContextMenu';
import { setUi } from '../lib/stores';
import { go } from '../lib/nav';
import { coverUrl } from '../lib/api';
import { useDebounced } from '../lib/hooks';

export function useHistoryIdx() {
  const loc = useLocation();
  const type = useNavigationType();
  const max = useRef(0);
  const idx = (window.history.state && window.history.state.idx) || 0;
  if (type === 'PUSH' || type === 'REPLACE') max.current = idx; else max.current = Math.max(max.current, idx);
  void loc;
  return { idx, max: max.current };
}

export function Avatar({ user }) {
  const [bad, setBad] = useState(false);
  const initial = (user.display_name || user.email || '?').trim().charAt(0).toUpperCase();
  return <span className="avatar" style={{ width: 32, height: 32, fontSize: 14 }}>{user.avatar_id && !bad ? <img src={coverUrl(user.avatar_id, 96)} alt="" onError={() => setBad(true)} /> : initial}</span>;
}

export default function TopBar() {
  const user = useStore(authStore, (s) => s.user);
  const theme = useStore(settingsStore, (s) => s.theme);
  const nav = useNavigate();
  const loc = useLocation();
  const { idx, max } = useHistoryIdx();
  const params = new URLSearchParams(loc.search);
  const onSearch = loc.pathname === '/search';
  const [q, setQ] = useState(onSearch ? params.get('q') || '' : '');
  const dq = useDebounced(q, 250);
  const first = useRef(true);
  useEffect(() => { if (!onSearch) setQ(''); else setQ(new URLSearchParams(loc.search).get('q') || ''); }, [onSearch]); // eslint-disable-line
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const cur = new URLSearchParams(window.location.search).get('q') || '';
    if (dq === cur && window.location.pathname === '/search') return;
    if (!dq && window.location.pathname !== '/search') return;
    nav(`/search${dq ? `?q=${encodeURIComponent(dq)}` : ''}`, { replace: window.location.pathname === '/search' });
  }, [dq]); // eslint-disable-line

  const acct = (e) => {
    const items = [
      { label: 'Account', icon: 'user', onClick: () => go('/account') },
      { label: 'Settings', icon: 'settings', onClick: () => go('/settings') },
      { label: 'Your stats', icon: 'chart', onClick: () => go('/stats') },
      { label: 'Wrapped', icon: 'sparkle', onClick: () => go('/wrapped') },
      { label: 'Activity', icon: 'clock', onClick: () => go('/activity') },
      { label: 'Contribute music', icon: 'upload', onClick: () => go('/contribute') },
    ];
    if (user && user.role === 'admin') items.push({ label: 'Admin', icon: 'shield', onClick: () => go('/admin') });
    items.push({ hr: true },
      { label: theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme', icon: 'moon', onClick: () => updateSettings({ theme: theme === 'light' ? 'dark' : 'light' }) },
      { label: 'Keyboard shortcuts', icon: 'info', onClick: () => setUi({ shortcutsOpen: true }) },
      { hr: true },
      { label: 'Log out', icon: 'logout', onClick: async () => { await logout(); go('/login'); } });
    openMenu(e, items, { anchor: true, alignRight: true });
  };

  // Phones: tab destinations show the logo; deeper pages (album, artist, settings…) get a back button instead.
  const root = ['/', '/search', '/library', '/account'].includes(loc.pathname);
  return (
    <header className={`topbar ${onSearch ? 'on-search' : ''}`} data-testid="topbar">
      {root && <span className="top-title" aria-hidden="true"><Logo size={26} /></span>}
      <div className={`top-nav ${root ? '' : 'has-back'}`}>
        <button className="icon-btn" aria-label="Go back" disabled={idx <= 0 && root} onClick={() => (idx <= 0 ? nav('/') : nav(-1))} data-testid="nav-back"><Icon name="back" /></button>
        <button className="icon-btn" aria-label="Go forward" disabled={idx >= max} onClick={() => nav(1)} data-testid="nav-forward"><Icon name="forward" /></button>
      </div>
      <form className="searchbox" role="search" onSubmit={(e) => { e.preventDefault(); nav(`/search?q=${encodeURIComponent(q)}`); }}>
        <Icon name="search" />
        <label htmlFor="global-search" className="sr-only">Search songs, artists, albums and playlists</label>
        <input id="global-search" type="search" placeholder="Search songs, artists, albums" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" data-testid="search-input"
          onFocus={() => { if (!onSearch) nav('/search'); }} />
        <kbd aria-hidden="true">/</kbd>
      </form>
      <span className="spacer" />
      <div className="acct">
        <button className="icon-btn" aria-label="Account menu" aria-haspopup="menu" onClick={acct} data-testid="account-menu">{user ? <Avatar user={user} /> : <Icon name="user" />}</button>
      </div>
    </header>
  );
}
