import React from 'react';
import { NavLink } from 'react-router-dom';
import Icon from '../components/Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';

export default function TabBar() {
  const rp = useStore(uiStore, (s) => s.rightPanel);
  return (
    <nav className="tabbar" aria-label="Primary" data-testid="tabbar">
      <NavLink to="/" end className={({ isActive }) => (isActive ? 'active' : '')}><Icon name="home" size={24} />Home</NavLink>
      <NavLink to="/search" className={({ isActive }) => (isActive ? 'active' : '')}><Icon name="search" size={24} />Search</NavLink>
      <NavLink to="/library" className={({ isActive }) => (isActive ? 'active' : '')}><Icon name="library" size={24} />Library</NavLink>
      <button className={rp === 'queue' ? 'active' : ''} onClick={() => setUi({ rightPanel: rp === 'queue' ? null : 'queue' })} aria-pressed={rp === 'queue'} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 2, fontSize: 11, color: rp === 'queue' ? 'var(--text)' : 'var(--muted)', minHeight: 44 }}><Icon name="queue" size={24} />Queue</button>
      <NavLink to="/account" className={({ isActive }) => (isActive ? 'active' : '')}><Icon name="user" size={24} />You</NavLink>
    </nav>
  );
}
