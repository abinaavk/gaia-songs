import React from 'react';
import { Link } from 'react-router-dom';
import { Async, SkeletonRows } from '../../components/States';
import Icon from '../../components/Icon';
import { useApi } from '../../lib/hooks';
import { bytes, ago } from '../../lib/fmt';
import { PageTitle, Stat, fmtVal, humanKey } from './common';

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export default function Dashboard() {
  const state = useApi('/api/admin/dashboard');
  return (
    <div>
      <PageTitle title="Dashboard" />
      <Async state={state} skeleton={<SkeletonRows n={4} />}>
        {(d) => {
          const t = d.tracks || {};
          const j = d.jobs || {};
          const todo = [];
          if (t.draft) todo.push({ to: '/admin/tracks?status=draft', icon: 'album', text: `${plural(t.draft, 'song')} uploaded but not published yet`, cta: 'Review and publish' });
          if (d.pending_submissions) todo.push({ to: '/admin/submissions?status=pending', icon: 'list', text: `${plural(d.pending_submissions, 'contribution')} waiting for review`, cta: 'Review' });
          if (t.failed || j.failed) todo.push({ to: '/admin/jobs', icon: 'warn', text: `${plural((t.failed || 0) + (j.failed || 0), 'upload')} failed to convert`, cta: 'See what went wrong' });
          if (d.ffmpeg === false && d.process_audio) todo.push({ to: null, icon: 'warn', text: 'Conversion is on, but ffmpeg is missing. Songs are stored as they are until ffmpeg is installed.' });
          if (d.disk && d.disk.level && d.disk.level !== 'ok') todo.push({ to: null, icon: 'warn', text: `The disk is ${Math.round(d.disk.percent)}% full (${bytes(d.disk.free_bytes)} free).` });
          return (
            <>
              <section className="card adm-todo" aria-label="Needs your attention">
                {todo.length ? (
                  <>
                    <h3>Needs your attention</h3>
                    <ul>
                      {todo.map((x) => (
                        <li key={x.text}>
                          <Icon name={x.icon} size={18} />
                          <span className="grow">{x.text}</span>
                          {x.to && <Link className="btn btn-sm" to={x.to}>{x.cta}</Link>}
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <p className="adm-allgood"><Icon name="check" size={18} /> Everything is up to date. <Link to="/admin/upload">Upload songs</Link></p>
                )}
              </section>
              <div className="adm-grid" data-testid="dashboard-stats">
                <Stat label="Published songs" value={fmtVal(t.published ?? 0)} />
                <Stat label="Drafts" value={fmtVal(t.draft ?? 0)} />
                <Stat label="Albums" value={fmtVal(d.albums)} />
                <Stat label="Artists" value={fmtVal(d.artists)} />
                <Stat label="People" value={fmtVal(d.users)} />
                <Stat label="Active this week" value={fmtVal(d.active_users_7d)} />
                <Stat label="Plays this week" value={fmtVal(d.plays_7d)} />
                <Stat label="Music on disk" value={bytes(d.storage_bytes || 0)} />
                {d.disk && <Stat label="Free disk space" value={bytes(d.disk.free_bytes)} />}
                <Stat label="Processing now" value={fmtVal((j.queued || 0) + (j.running || 0))} />
              </div>
              {Array.isArray(d.recent_audit) && d.recent_audit.length > 0 && (
                <section className="card" style={{ marginTop: 16 }} aria-label="Recent admin actions">
                  <div className="row"><h3 style={{ margin: 0 }}>Recent admin actions</h3><span className="spacer" /><Link to="/admin/audit" className="btn btn-sm">Audit log</Link></div>
                  <ul className="adm-list" style={{ marginTop: 8 }}>
                    {d.recent_audit.slice(0, 8).map((a) => (
                      <li key={a.id}>
                        <span style={{ flex: 1, minWidth: 0 }}>
                          <span className="ell" style={{ display: 'block' }}>{humanKey(String(a.action).replace(/\./g, ' '))}</span>
                          <span className="muted ell" style={{ display: 'block', fontSize: 12 }}>{a.actor?.display_name || a.actor?.email || 'Token'} · {ago(a.ts)}</span>
                        </span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              <p className="muted" style={{ fontSize: 12, marginTop: 12 }}>Gaia Songs {d.version}</p>
            </>
          );
        }}
      </Async>
    </div>
  );
}
