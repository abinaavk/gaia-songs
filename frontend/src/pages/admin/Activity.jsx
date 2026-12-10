import React, { useEffect, useState } from 'react';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { qs } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { dateTime, dur } from '../../lib/fmt';
import { PageTitle, Field, Pager, Stat, toList, totalOf, fmtVal, humanKey, nameOf } from './common';

const LIMIT = 50;
export const ACTIVITY_TYPES = ['login', 'logout', 'register', 'password_change', 'play', 'like', 'unlike', 'playlist_create', 'playlist_edit', 'device_transfer', 'remote_command', 'upload', 'contribute', 'search', 'settings_change'];

function BarChart({ rows }) {
  if (!rows.length) return null;
  const max = Math.max(1, ...rows.map((r) => r.v));
  const w = 600, h = 100, bw = w / rows.length;
  return (
    <svg className="adm-bar-chart" viewBox={`0 0 ${w} ${h + 14}`} role="img" aria-label="Listening time per day" preserveAspectRatio="none">
      {rows.map((r, i) => <rect key={i} x={i * bw + 1} width={Math.max(1, bw - 2)} y={h - (r.v / max) * h} height={(r.v / max) * h} rx="2"><title>{`${r.d}: ${dur(r.v)}`}</title></rect>)}
      <text x="0" y={h + 11}>{rows[0].d}</text>
      <text x={w} y={h + 11} textAnchor="end">{rows[rows.length - 1].d}</text>
    </svg>
  );
}

function Stats() {
  const state = useApi('/api/admin/stats');
  return (
    <Async state={state} skeleton={<SkeletonRows n={2} />}>
      {(d) => {
        const scal = Object.entries(d || {}).filter(([, v]) => v == null || typeof v !== 'object');
        const days = (d && Array.isArray(d.by_day) ? d.by_day : []).map((x) => ({ d: x.day, v: x.ms || 0 }));
        return (
          <section aria-label="Global stats" style={{ marginBottom: 20 }}>
            {scal.length > 0 && <div className="adm-grid">{scal.map(([k, v]) => <Stat key={k} label={humanKey(k)} value={k.endsWith('_ms') ? dur(v) : fmtVal(v)} />)}</div>}
            {days.length > 0 && <div className="card"><h4 style={{ marginBottom: 8 }}>Listening per day</h4><BarChart rows={days} /></div>}
          </section>
        );
      }}
    </Async>
  );
}

export default function Activity() {
  const [type, setType] = useState('');
  const [userId, setUserId] = useState('');
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [type, userId]);
  const state = useApi(`/api/admin/activity${qs({ user_id: userId, type, offset, limit: LIMIT })}`);
  return (
    <div>
      <PageTitle title="Activity" />
      <Stats />
      <div className="adm-toolbar">
        <Field label="Event type">
          <select className="select" value={type} onChange={(e) => setType(e.target.value)} data-testid="activity-type">
            <option value="">All types</option>
            {ACTIVITY_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </Field>
        <Field label="User ID"><input className="input" inputMode="numeric" value={userId} onChange={(e) => setUserId(e.target.value.replace(/\D/g, ''))} /></Field>
      </div>
      <Async state={state} skeleton={<SkeletonRows />}>
        {(d) => {
          const items = toList(d, 'activity');
          if (!items.length) return <Empty icon="clock" title="No activity" />;
          return (
            <>
              <div className="table-wrap"><table className="table" data-testid="activity-table">
                <thead><tr><th>When</th><th>User</th><th>Type</th><th>Detail</th></tr></thead>
                <tbody>{items.map((r, i) => (
                  <tr key={r.id ?? i}>
                    <td>{dateTime(r.created_at)}</td>
                    <td>{r.user_email || r.display_name || nameOf(r.user) || r.user_id || ''}</td>
                    <td><span className="badge">{r.type}</span></td>
                    <td className="muted" style={{ overflowWrap: 'anywhere' }}>{typeof r.detail === 'object' && r.detail ? JSON.stringify(r.detail) : r.detail || ''}</td>
                  </tr>))}</tbody></table></div>
              <Pager offset={offset} limit={LIMIT} total={totalOf(d, items)} onChange={setOffset} />
            </>
          );
        }}
      </Async>
    </div>
  );
}
