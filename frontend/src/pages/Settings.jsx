import React, { useState, useEffect, useRef } from 'react';
import { useStore } from '../lib/store';
import { settingsStore, authStore, updateSettings, applyTheme, ACCENTS, setUi, toast, toastError } from '../lib/stores';
import { api } from '../lib/api';
import { bytes } from '../lib/fmt';
import { useDocTitle } from '../lib/hooks';
import { useDownloads, removeDownload, clearAll, offlineSupported } from '../lib/offline';
import Icon from '../components/Icon';
import { Confirm } from '../components/Modal';
import './pages.css';

const CAPS = [[256, '256 MB'], [512, '512 MB'], [1024, '1 GB'], [2048, '2 GB'], [5120, '5 GB'], [10240, '10 GB']];
const QUALITIES = [['auto', 'Auto (saves data on mobile networks)'], ['original', 'Original (lossless / source)'], ['high', 'High'], ['normal', 'Normal'], ['low', 'Low (saves data)']];

function Section({ id, title, children }) {
  return (
    <section className="card set-section" aria-labelledby={`set-${id}`}>
      <h2 className="h-sec" id={`set-${id}`} style={{ marginTop: 0 }}>{title}</h2>
      {children}
    </section>
  );
}

function Toggle({ id, label, hint, checked, onChange, testid }) {
  return (
    <div className="set-row">
      <label htmlFor={id} className="set-label"><span>{label}</span>{hint && <span className="hint muted">{hint}</span>}</label>
      <input id={id} type="checkbox" role="switch" className="switch" checked={!!checked} onChange={(e) => onChange(e.target.checked)} data-testid={testid} />
    </div>
  );
}

function Segmented({ label, value, options, onChange, testid }) {
  return (
    <div className="set-row" role="radiogroup" aria-label={label} data-testid={testid}>
      <span className="set-label"><span>{label}</span></span>
      <div className="row wrap" style={{ gap: 6 }}>
        {options.map(([v, text]) => (
          <button key={v} type="button" role="radio" aria-checked={value === v} className={`chip ${value === v ? 'on' : ''}`} onClick={() => onChange(v)}>{text}</button>
        ))}
      </div>
    </div>
  );
}

function Offline({ s }) {
  const { list, usage } = useDownloads();
  const [est, setEst] = useState(null);
  const [confirm, setConfirm] = useState(false);
  useEffect(() => {
    if (navigator.storage && navigator.storage.estimate) navigator.storage.estimate().then(setEst).catch(() => {});
  }, [usage]);
  const cap = (Number(s.offlineCap) || 2048) * 1024 * 1024;
  const pct = Math.min(100, (usage / cap) * 100);
  return (
    <Section id="offline" title="Offline and storage">
      {!offlineSupported() && <p className="muted">Offline downloads are not available in this browser (or this page is not served securely).</p>}
      <div className="set-row">
        <label htmlFor="set-cap" className="set-label"><span>Storage limit</span><span className="hint muted">Downloads stop when this is reached</span></label>
        <select id="set-cap" className="select" value={CAPS.some((c) => c[0] === s.offlineCap) ? s.offlineCap : 2048}
          onChange={(e) => updateSettings({ offlineCap: Number(e.target.value) })} data-testid="settings-offline-cap">
          {CAPS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
        </select>
      </div>
      <div style={{ margin: '8px 0 16px' }}>
        <div className="progress" role="progressbar" aria-label="Offline storage used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)}><i style={{ width: `${pct}%` }} /></div>
        <p className="muted" style={{ margin: '6px 0 0' }} data-testid="settings-offline-usage">
          {bytes(usage) || '0 B'} of {bytes(cap)} used by {list.length} downloaded {list.length === 1 ? 'track' : 'tracks'}
          {est && est.quota ? ` · Browser storage: ${bytes(est.usage)} of ${bytes(est.quota)}` : ''}
        </p>
      </div>
      {list.length === 0 ? <p className="muted">No downloaded tracks. Use the download option on a track, album or playlist to listen offline.</p> : (
        <ul className="dl-list">
          {list.map((m) => (
            <li key={m.id} className="dl-item">
              <span className="dl-t ell"><b>{(m.track && m.track.title) || `Track ${m.id}`}</b> <span className="muted">{m.track && m.track.artist && m.track.artist.name}</span></span>
              <span className="muted small">{bytes(m.bytes)}</span>
              <button className="icon-btn" aria-label={`Remove download ${(m.track && m.track.title) || m.id}`} onClick={() => removeDownload(m.id).catch(toastError)}><Icon name="trash" /></button>
            </li>
          ))}
        </ul>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <button className="btn btn-danger" disabled={!list.length} onClick={() => setConfirm(true)} data-testid="settings-clear-downloads">Clear all downloads</button>
      </div>
      {confirm && <Confirm title="Clear all downloads" danger confirmLabel="Clear all" message="Remove every downloaded track from this device? Your library is not affected."
        onClose={() => setConfirm(false)} onConfirm={() => clearAll().then(() => toast('Downloads cleared', 'success')).catch(toastError)} />}
    </Section>
  );
}

function DataSection() {
  const file = useRef(null);
  const [busy, setBusy] = useState(false);
  const doExport = async () => {
    setBusy(true);
    try {
      const data = await api('/api/me/export');
      const blob = new Blob([typeof data === 'string' ? data : JSON.stringify(data, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `gaia-songs-export-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      toast('Export downloaded', 'success');
    } catch (e) { toastError(e); } finally { setBusy(false); }
  };
  const doImport = async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!f) return;
    setBusy(true);
    try {
      const body = JSON.parse(await f.text());
      await api('/api/me/import', { method: 'POST', body });
      toast('Import complete', 'success');
    } catch (err) {
      toastError(err instanceof SyntaxError ? new Error('That file is not valid JSON.') : err);
    } finally { setBusy(false); }
  };
  return (
    <Section id="data" title="Your data">
      <p className="muted" style={{ marginTop: 0 }}>Export your playlists, likes and settings as a JSON file, or import a previous export.</p>
      <div className="row wrap">
        <button className="btn" onClick={doExport} disabled={busy} data-testid="settings-export"><Icon name="download" size={16} /> Export my data</button>
        <button className="btn" onClick={() => file.current && file.current.click()} disabled={busy} data-testid="settings-import"><Icon name="upload" size={16} /> Import data</button>
        <input ref={file} type="file" accept="application/json,.json" className="sr-only" tabIndex={-1} aria-label="Choose export file to import" onChange={doImport} />
      </div>
    </Section>
  );
}

export default function Settings() {
  useDocTitle('Settings');
  const s = useStore(settingsStore);
  const transcodes = useStore(authStore, (a) => a.config?.transcoding !== false);
  const set = (patch, theme) => { updateSettings(patch); if (theme) applyTheme(); };
  const custom = /^#[0-9a-f]{6}$/i.test(s.accent) ? s.accent : '#2dd4bf';
  return (
    <div className="page settings-page">
      <h1 className="h-page">Settings</h1>

      <Section id="appearance" title="Appearance">
        <Segmented label="Theme" value={s.theme} testid="settings-theme" onChange={(v) => set({ theme: v }, true)}
          options={[['dark', 'Dark'], ['light', 'Light'], ['system', 'System']]} />
        <div className="set-row" role="group" aria-label="Accent colour" data-testid="settings-accent">
          <span className="set-label"><span>Accent colour</span></span>
          <div className="row wrap" style={{ gap: 8 }}>
            {ACCENTS.map(([name, hex]) => (
              <button key={hex} type="button" className={`swatch ${s.accent.toLowerCase() === hex ? 'on' : ''}`} style={{ background: hex }}
                aria-label={name} aria-pressed={s.accent.toLowerCase() === hex} title={name} onClick={() => set({ accent: hex }, true)}>
                {s.accent.toLowerCase() === hex && <Icon name="check" size={16} style={{ color: '#000' }} />}
              </button>
            ))}
            <label className="swatch-custom">
              <span className="sr-only">Custom accent colour</span>
              <input type="color" value={custom} onChange={(e) => set({ accent: e.target.value }, true)} data-testid="settings-accent-custom" />
            </label>
          </div>
        </div>
        <Segmented label="Density" value={s.density} testid="settings-density" onChange={(v) => set({ density: v }, true)}
          options={[['comfortable', 'Comfortable'], ['compact', 'Compact']]} />
      </Section>

      <Section id="playback" title="Playback">
        <div className="set-row">
          <label htmlFor="set-xfade" className="set-label"><span>Crossfade</span><span className="hint muted">Blend the end of a track into the next</span></label>
          <div className="row" style={{ gap: 10 }}>
            <input id="set-xfade" type="range" min="0" max="12" step="1" value={s.crossfade} className="range"
              aria-valuetext={s.crossfade ? `${s.crossfade} seconds` : 'Off'} onChange={(e) => set({ crossfade: Number(e.target.value) })} data-testid="settings-crossfade" />
            <output htmlFor="set-xfade" style={{ minWidth: 44, textAlign: 'right' }}>{s.crossfade ? `${s.crossfade} s` : 'Off'}</output>
          </div>
        </div>
        <Toggle id="set-gapless" label="Gapless playback" hint="Remove silence between tracks" checked={s.gapless} onChange={(v) => set({ gapless: v })} testid="settings-gapless" />
        <Toggle id="set-norm" label="Normalize volume" hint="Use ReplayGain so tracks play at a similar loudness" checked={s.normalize} onChange={(v) => set({ normalize: v })} testid="settings-normalize" />
        {transcodes ? (
          <div className="set-row">
            <label htmlFor="set-quality" className="set-label"><span>Streaming quality</span></label>
            <select id="set-quality" className="select" value={s.quality} onChange={(e) => set({ quality: e.target.value })} data-testid="settings-quality">
              {QUALITIES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </div>
        ) : (
          <div className="set-row">
            <span className="set-label"><span>Streaming quality</span><span className="hint muted">Songs play exactly as they were uploaded</span></span>
          </div>
        )}
      </Section>

      <Offline s={s} />
      <DataSection />

      <Section id="keys" title="Keyboard shortcuts">
        <button className="btn" onClick={() => setUi({ shortcutsOpen: true })} data-testid="settings-shortcuts"><Icon name="key" size={16} /> Show keyboard shortcuts</button>
      </Section>
    </div>
  );
}
