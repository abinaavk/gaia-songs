import React, { useEffect, useState } from 'react';
import { Async, SkeletonRows } from '../../components/States';
import { put } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, Check, humanKey } from './common';

export default function Settings() {
  const state = useApi('/api/admin/settings');
  const [vals, setVals] = useState(null);
  const [bad, setBad] = useState({});
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!state.data) return;
    const src = state.data.settings && typeof state.data.settings === 'object' && !Array.isArray(state.data.settings) ? state.data.settings : state.data;
    const v = {};
    Object.entries(src).forEach(([k, x]) => { v[k] = (x !== null && typeof x === 'object') ? JSON.stringify(x, null, 2) : x; });
    setVals({ src, v });
  }, [state.data]);

  const set = (k, x) => setVals((s) => ({ ...s, v: { ...s.v, [k]: x } }));
  const save = async (e) => {
    e.preventDefault();
    const out = {}; const errs = {};
    Object.entries(vals.src).forEach(([k, orig]) => {
      const x = vals.v[k];
      if (orig !== null && typeof orig === 'object') { try { out[k] = JSON.parse(x); } catch { errs[k] = 'Not valid JSON'; } }
      else if (typeof orig === 'number') out[k] = x === '' ? null : Number(x);
      else out[k] = x;
    });
    setBad(errs);
    if (Object.keys(errs).length) { toastError({ message: 'Fix the highlighted fields first.' }); return; }
    setBusy(true);
    try { await put('/api/admin/settings', out); toast('Settings saved', 'success'); state.reload(); } catch (er) { toastError(er); } finally { setBusy(false); }
  };

  return (
    <div>
      <PageTitle title="Settings" />
      <Async state={state} skeleton={<SkeletonRows n={5} />}>
        {() => vals && (
          <form className="card" onSubmit={save} data-testid="settings-form">
            <div className="form-grid">
              {Object.entries(vals.src).map(([k, orig]) => {
                const x = vals.v[k];
                if (typeof orig === 'boolean') return <div key={k} style={{ marginBottom: 14 }}><Check label={humanKey(k)} checked={!!x} onChange={(v) => set(k, v)} /></div>;
                if (orig !== null && typeof orig === 'object') return (
                  <Field key={k} label={humanKey(k)} hint={bad[k] ? undefined : 'JSON'} className="span-all">
                    <textarea className="textarea" value={x} spellCheck="false" aria-invalid={!!bad[k]} onChange={(e) => set(k, e.target.value)} style={{ fontFamily: 'ui-monospace, monospace', minHeight: 120 }} />
                    {bad[k] && <span className="adm-err" role="alert">{bad[k]}</span>}
                  </Field>
                );
                return <Field key={k} label={humanKey(k)}><input className="input" type={typeof orig === 'number' ? 'number' : 'text'} step="any" value={x ?? ''} onChange={(e) => set(k, e.target.value)} /></Field>;
              })}
            </div>
            {!Object.keys(vals.src).length && <p className="muted">No settings are exposed by the server.</p>}
            <button className="btn btn-primary" type="submit" disabled={busy}>Save settings</button>
          </form>
        )}
      </Async>
    </div>
  );
}
