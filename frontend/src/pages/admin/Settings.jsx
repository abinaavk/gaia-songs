import React, { useEffect, useState } from 'react';
import { Async, SkeletonRows } from '../../components/States';
import { put } from '../../lib/api';
import { useApi } from '../../lib/hooks';
import { toast, toastError } from '../../lib/stores';
import { PageTitle, Field, Check } from './common';

const REG_LABEL = { invite: 'Invite only', open: 'Anyone can sign up', closed: 'Closed to new people' };

export default function Settings() {
  const state = useApi('/api/admin/settings');
  const [v, setV] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (state.data) setV({ ...state.data }); }, [state.data]);
  const set = (p) => setV((x) => ({ ...x, ...p }));

  const save = async (e) => {
    e.preventDefault();
    const out = { ...v };
    delete out.registration_effective;
    delete out.ffmpeg_available;
    ['aac_bitrate_k', 'transcode_cache_mb', 'max_queue'].forEach((k) => { if (k in out) out[k] = out[k] === '' ? null : Number(out[k]); });
    setBusy(true);
    try { await put('/api/admin/settings', out); toast('Settings saved', 'success'); state.reload(); } catch (er) { toastError(er); } finally { setBusy(false); }
  };

  return (
    <div>
      <PageTitle title="Settings" />
      <Async state={state} skeleton={<SkeletonRows n={5} />}>
        {() => v && (
          <form onSubmit={save} data-testid="settings-form" className="adm-settings">
            <section className="card">
              <h3>People</h3>
              <Field label="Who can create an account" hint={`Right now: ${REG_LABEL[v.registration_effective] || v.registration_effective || 'unknown'}`}>
                <select className="select" value={v.registration ?? ''} onChange={(e) => set({ registration: e.target.value || null })}>
                  <option value="">Use the server default</option>
                  <option value="invite">Invite only</option>
                  <option value="open">Anyone can sign up</option>
                  <option value="closed">Closed to new people</option>
                </select>
              </Field>
              <Check label="Let listeners contribute songs for review" checked={!!v.allow_contribute} onChange={(x) => set({ allow_contribute: x })} />
            </section>
            <section className="card">
              <h3>Audio files</h3>
              <p className="muted" style={{ marginTop: 0 }}>
                {v.process_audio
                  ? 'Uploads are converted with ffmpeg and played at the quality each listener picks. This uses a lot of processor time.'
                  : 'Uploads are stored exactly as they are and play straight away. Nothing is converted, so this suits a small server.'}
              </p>
              <Check label="Convert uploads with ffmpeg (for a stronger server)" checked={!!v.process_audio} disabled={!v.process_audio && v.ffmpeg_available === false}
                onChange={(x) => set({ process_audio: x })} testid="settings-process-audio" />
              {v.ffmpeg_available === false && <p className="muted small" style={{ margin: '4px 0 0 30px' }}>ffmpeg isn't installed on this server, so conversion is not available.</p>}
              {v.process_audio && (
                <div className="adm-sub">
                  <Check label="Keep the original file of every upload" checked={!!v.keep_original} onChange={(x) => set({ keep_original: x })} />
                  <Check label="Also make an Opus copy (smaller, good on phones)" checked={!!v.make_opus} onChange={(x) => set({ make_opus: x })} />
                  <Check label="Also make a FLAC copy (lossless)" checked={!!v.make_flac} onChange={(x) => set({ make_flac: x })} />
                  <div className="form-grid" style={{ marginTop: 12 }}>
                    <Field label="AAC quality (kbps)" hint="64 to 512. 256 is close to CD quality.">
                      <input className="input" type="number" min="64" max="512" step="1" value={v.aac_bitrate_k ?? ''} onChange={(e) => set({ aac_bitrate_k: e.target.value })} />
                    </Field>
                    <Field label="Space for converted copies (MB)" hint="Older copies are removed when this fills up.">
                      <input className="input" type="number" min="0" step="1" value={v.transcode_cache_mb ?? ''} onChange={(e) => set({ transcode_cache_mb: e.target.value })} />
                    </Field>
                  </div>
                </div>
              )}
            </section>
            <section className="card">
              <h3>Playback</h3>
              <Field label="Longest queue (songs)" hint="10 to 100000">
                <input className="input" type="number" min="10" max="100000" step="1" value={v.max_queue ?? ''} onChange={(e) => set({ max_queue: e.target.value })} />
              </Field>
            </section>
            <div className="row"><span className="spacer" /><button className="btn btn-primary" type="submit" disabled={busy}>Save settings</button></div>
          </form>
        )}
      </Async>
    </div>
  );
}
