import React, { useEffect, useState, useCallback } from 'react';
import { Empty, ErrorState, SkeletonRows } from '../../components/States';
import { get, post } from '../../lib/api';
import { ago } from '../../lib/fmt';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, StatusBadge, toList, usePoll } from './common';

export default function Jobs() {
  const [jobs, setJobs] = useState(null);
  const [err, setErr] = useState(null);
  const load = useCallback(() => get('/api/admin/jobs').then((d) => { setJobs(toList(d, 'jobs')); setErr(null); }).catch(setErr), []);
  useEffect(() => { load(); }, [load]);
  usePoll(load, 3000);
  const act = async (j, a) => { try { await post(`/api/admin/jobs/${j.id}/${a}`); toast(a === 'retry' ? 'Trying again' : 'Cancelled', 'success'); load(); } catch (e) { toastError(e); } };

  return (
    <div>
      <PageTitle title="Jobs"><span className="muted">Refreshes every 3 seconds</span><button className="btn btn-sm" onClick={load}>Refresh now</button></PageTitle>
      {err && !jobs && <ErrorState error={err} onRetry={load} />}
      {!err && !jobs && <SkeletonRows />}
      {jobs && !jobs.length && <Empty icon="clock" title="No jobs">Processing jobs appear here after uploads.</Empty>}
      {jobs && jobs.length > 0 && (
        <div className="table-wrap">
          <table className="table" data-testid="jobs-table">
            <thead><tr><th>ID</th><th>Type</th><th>Status</th><th>Progress</th><th>Target</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {jobs.map((j) => {
                const p = typeof j.progress === 'number' ? (j.progress <= 1 ? j.progress * 100 : j.progress) : null;
                const st = String(j.state || j.status || '').toLowerCase();
                return (
                  <tr key={j.id}>
                    <td>#{j.id}</td>
                    <td>{j.type || j.kind || 'job'}</td>
                    <td>
                      <StatusBadge status={j.state || j.status} />
                      {st === 'running' && j.stage && <div className="muted small">{j.stage}</div>}
                      {j.stalled && <div className="adm-err">No progress for {Math.round((j.quiet_s || 0) / 60)} min. The server retries stuck jobs on its own.</div>}
                      {j.error && <div className="adm-err">{String(j.error)}</div>}
                    </td>
                    <td style={{ minWidth: 100 }}>{p != null && <div className="progress" role="progressbar" aria-valuenow={Math.round(p)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${p}%` }} /></div>}</td>
                    <td>{j.filename || j.title || (j.track_id ? `Track ${j.track_id}` : '')}</td>
                    <td>{ago(j.updated_at || j.created_at)}</td>
                    <td><div className="adm-actions">
                      {(st === 'failed' || st === 'error' || st === 'cancelled' || j.stalled) && <button className="btn btn-sm" onClick={() => act(j, 'retry')}>Retry</button>}
                      {(st === 'queued' || st === 'pending' || st === 'processing' || st === 'running') && <button className="btn btn-sm btn-danger" onClick={() => act(j, 'cancel')}>Cancel</button>}
                    </div></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
