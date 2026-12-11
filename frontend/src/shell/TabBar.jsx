import React from 'react';
import { NavLink } from 'react-router-dom';
import Icon from '../components/Icon';

// Phone navigation bar: four destinations. The queue lives in the now playing view and the mini player menu.
const TABS = [['/', 'home', 'Home', true], ['/search', 'search', 'Search'], ['/library', 'library', 'Library'], ['/account', 'user', 'You']];

export default function TabBar() {
  return (
    <nav className="tabbar" aria-label="Primary" data-testid="tabbar">
      {TABS.map(([to, icon, label, end]) => (
        <NavLink key={to} to={to} end={end} className={({ isActive }) => (isActive ? 'active' : '')}><Icon name={icon} size={22} />{label}</NavLink>
      ))}
    </nav>
  );
}
