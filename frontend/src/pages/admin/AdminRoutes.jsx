import React from 'react';
import { NavLink, Navigate, Route, Routes } from 'react-router-dom';
import './admin.css';
import Dashboard from './Dashboard';
import Upload from './Upload';
import Tracks from './Tracks';
import Albums from './Albums';
import Artists from './Artists';
import Submissions from './Submissions';
import Users from './Users';
import Tokens from './Tokens';
import Settings from './Settings';
import Audit from './Audit';
import Activity from './Activity';
import Jobs from './Jobs';

const NAV = [
  ['dashboard', 'Dashboard'], ['upload', 'Upload'], ['tracks', 'Tracks'], ['albums', 'Albums'], ['artists', 'Artists'],
  ['submissions', 'Submissions'], ['users', 'Users'], ['tokens', 'API tokens'], ['settings', 'Settings'],
  ['audit', 'Audit log'], ['activity', 'Activity'], ['jobs', 'Jobs'],
];

export default function AdminRoutes() {
  return (
    <div className="page" data-testid="admin-root">
      <h1 className="h-page">Admin</h1>
      <nav className="admin-nav" aria-label="Admin sections" data-testid="admin-nav">
        {NAV.map(([p, label]) => <NavLink key={p} to={p} className={({ isActive }) => (isActive ? 'active' : '')}>{label}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={<Navigate to="dashboard" replace />} />
        <Route path="dashboard" element={<Dashboard />} />
        <Route path="upload" element={<Upload />} />
        <Route path="tracks" element={<Tracks />} />
        <Route path="albums" element={<Albums />} />
        <Route path="artists" element={<Artists />} />
        <Route path="submissions" element={<Submissions />} />
        <Route path="users" element={<Users />} />
        <Route path="tokens" element={<Tokens />} />
        <Route path="settings" element={<Settings />} />
        <Route path="audit" element={<Audit />} />
        <Route path="activity" element={<Activity />} />
        <Route path="jobs" element={<Jobs />} />
        <Route path="*" element={<Navigate to="dashboard" replace />} />
      </Routes>
    </div>
  );
}
