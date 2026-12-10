import React from 'react';
import { Async, SkeletonRows } from '../../components/States';
import { useApi } from '../../lib/hooks';
import { PageTitle, Stat, humanKey, fmtVal } from './common';

function ListCard({ title, items }) {
  return (
    <section className="card" aria-label={humanKey(title)}>
      <h3 style={{ marginBottom: 8 }}>{humanKey(title)}</h3>
      {!items.length ? <p className="muted">Nothing to show yet.</p> : (
        <ul className="adm-list">
          {items.slice(0, 12).map((it, i) => {
            if (it == null || typeof it !== 'object') return <li key={i}>{fmtVal(it)}</li>;
            const label = it.title || it.name || it.label || it.filename || it.type || it.day || it.id || `#${i + 1}`;
            const sub = it.artist ? (it.artist.name || it.artist) : it.status || it.detail || it.created_at || '';
            const val = it.count ?? it.plays ?? it.play_count ?? it.value ?? it.total;
            return <li key={i}><span style={{ flex: 1, minWidth: 0 }}><span className="ell" style={{ display: 'block' }}>{String(label)}</span>{sub && typeof sub !== 'object' && <span className="muted ell" style={{ display: 'block', fontSize: 12 }}>{String(sub)}</span>}</span>{val != null && <strong>{fmtVal(val)}</strong>}</li>;
          })}
        </ul>
      )}
    </section>
  );
}

function ObjectCard({ title, obj }) {
  return (
    <section className="card" aria-label={humanKey(title)}>
      <h3 style={{ marginBottom: 8 }}>{humanKey(title)}</h3>
      <ul className="adm-list">
        {Object.entries(obj).map(([k, v]) => <li key={k}><span style={{ flex: 1 }}>{humanKey(k)}</span><strong>{fmtVal(v)}</strong></li>)}
      </ul>
    </section>
  );
}

export default function Dashboard() {
  const state = useApi('/api/admin/dashboard');
  return (
    <div>
      <PageTitle title="Dashboard" />
      <Async state={state} skeleton={<SkeletonRows n={4} />}>
        {(d) => {
          const entries = Object.entries(d || {});
          const scalars = entries.filter(([, v]) => v == null || typeof v !== 'object');
          const lists = entries.filter(([, v]) => Array.isArray(v));
          const objs = entries.filter(([, v]) => v && typeof v === 'object' && !Array.isArray(v));
          const flat = objs.filter(([, v]) => Object.values(v).every((x) => x == null || typeof x !== 'object'));
          const nested = objs.filter((o) => !flat.includes(o));
          return (
            <>
              {scalars.length > 0 && <div className="adm-grid" data-testid="dashboard-stats">{scalars.map(([k, v]) => <Stat key={k} label={humanKey(k)} value={fmtVal(v)} />)}</div>}
              <div className="adm-two" style={{ marginTop: 16 }}>
                {flat.map(([k, v]) => <ObjectCard key={k} title={k} obj={v} />)}
                {lists.map(([k, v]) => <ListCard key={k} title={k} items={v} />)}
                {nested.map(([k, v]) => <section className="card" key={k}><h3>{humanKey(k)}</h3><pre className="adm-pre">{JSON.stringify(v, null, 2)}</pre></section>)}
              </div>
            </>
          );
        }}
      </Async>
    </div>
  );
}
