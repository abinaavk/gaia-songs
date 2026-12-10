import React, { useEffect, useState } from 'react';
import { Async, Empty, SkeletonRows } from '../../components/States';
import { qs } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { dateTime } from '../../lib/fmt';
import { PageTitle, Field, Pager, toList, totalOf, useDebouncedState, nameOf } from './common';

const LIMIT = 50;
export default function Audit() {
  const [actor, setActor, dActor] = useDebouncedState('');
  const [action, setAction, dAction] = useDebouncedState('');
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [dActor, dAction]);
  const state = useApi(`/api/admin/audit${qs({ offset, limit: LIMIT, actor: dActor, action: dAction })}`);
  return (
    <div>
      <PageTitle title="Audit log" />
      <div className="adm-toolbar">
        <Field label="Actor"><input className="input" value={actor} onChange={(e) => setActor(e.target.value)} placeholder="Email or user id" /></Field>
        <Field label="Action"><input className="input" value={action} onChange={(e) => setAction(e.target.value)} placeholder="e.g. track.publish" /></Field>
      </div>
      <Async state={state} skeleton={<SkeletonRows />}>
        {(d) => {
          const items = toList(d, 'entries');
          if (!items.length) return <Empty icon="shield" title="No audit entries" />;
          return (
            <>
              <div className="table-wrap"><table className="table" data-testid="audit-table">
                <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
                <tbody>{items.map((r, i) => (
                  <tr key={r.id ?? i}>
                    <td>{dateTime(r.created_at || r.ts)}</td>
                    <td>{r.actor_email || nameOf(r.actor) || r.user_email || r.actor_id || ''}</td>
                    <td><span className="badge">{r.action}</span></td>
                    <td>{r.target || [r.target_type, r.target_id].filter(Boolean).join(' ')}</td>
                    <td className="muted" style={{ maxWidth: 360, overflowWrap: 'anywhere' }}>{typeof r.detail === 'object' && r.detail ? JSON.stringify(r.detail) : r.detail || r.details || ''}</td>
                  </tr>))}</tbody></table></div>
              <Pager offset={offset} limit={LIMIT} total={totalOf(d, items)} onChange={setOffset} />
            </>
          );
        }}
      </Async>
    </div>
  );
}
