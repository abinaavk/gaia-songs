import React from 'react';
import { Link } from 'react-router-dom';
import Cover from './Cover';
import Icon from './Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, togglePlay, resumeHere, next, prev } from '../player/sync';
import { useSwipe } from '../lib/swipe';
import { SeekBar, Transport, VolumeControl, LikeButton, ConnectButton, ArtistLinks, SleepButton, usePosition, pct } from './PlayerParts';

function Mini({ s }) {
  const t = s.track;
  const pos = usePosition(500);
  // Swipe left or right on the mini player to change track, up to open the full player.
  const swipe = useSwipe({ left: () => next(), right: () => prev(), up: () => setUi({ npOpen: true }) });
  if (!t) return null;
  return (
    <div className="mini" data-testid="mini-player" {...swipe}>
      <button className="info" style={{ display: 'flex', gap: 10, alignItems: 'center', flex: 1, minWidth: 0 }} onClick={() => setUi({ npOpen: true })}>
        <Cover id={t.cover_id} color={t.color} size={96} />
        <span className="info"><span className="t ell">{t.title}</span><span className="s ell">{(t.artists?.length ? t.artists : [t.artist]).map((a) => a?.name).join(', ')}</span><span className="sr-only"> Open now playing</span></span>
      </button>
      <LikeButton track={t} />
      <button className="icon-btn" aria-label={s.is_playing ? 'Pause' : 'Play'} onClick={togglePlay}><Icon name={s.is_playing ? 'pause' : 'play'} size={22} /></button>
      <div className="bar"><i style={{ width: pct(pos, t.duration_ms) }} /></div>
    </div>
  );
}

export default function PlayerBar({ children }) {
  const s = useStore(playerStore, (x) => x.state);
  const me = useStore(playerStore, (x) => x.deviceId);
  const blocked = useStore(playerStore, (x) => x.blocked);
  const rp = useStore(uiStore, (x) => x.rightPanel);
  const t = s?.track;
  const activeDev = s && (s.devices || []).find((d) => d.id === s.active_device_id);
  const orphan = s && t && (!s.active_device_id || (activeDev && activeDev.online === false));
  const remote = s && s.active_device_id && s.active_device_id !== me && !orphan;
  return (
    <div className="bottom">
      {(remote || orphan || blocked) && (
        <div className="connect-banner" role="status" data-testid="connect-banner">
          <Icon name="devices" size={16} />
          {remote && <span>Playing on {activeDev?.name || 'another device'}</span>}
          {!remote && orphan && <span>Playback is paused. Continue on this device?</span>}
          {!remote && !orphan && blocked && <span>Your browser blocked autoplay.</span>}
          {(remote || orphan) && <button onClick={() => resumeHere()}>Resume here</button>}
          {blocked && !remote && <button onClick={() => { import('../player/engine').then((m) => m.getEngine().play()); }}>Tap to play</button>}
        </div>
      )}
      <div className="player" role="region" aria-label="Player" data-testid="player-bar">
        <div className="pl-left">
          {t ? (
            <>
              <button onClick={() => setUi({ npOpen: true })} aria-label="Open now playing" style={{ display: 'block' }}><Cover id={t.cover_id} color={t.color} size={96} /></button>
              <div style={{ minWidth: 0 }}>
                <span className="t ell" data-testid="now-title">{t.title}</span>
                <span className="s ell"><ArtistLinks track={t} /></span>
              </div>
              <LikeButton track={t} />
            </>
          ) : <span className="muted">Nothing playing</span>}
        </div>
        <div className="pl-mid player-full"><Transport /><SeekBar /></div>
        <div className="pl-right player-full">
          <button className={`icon-btn ${rp === 'details' ? 'on' : ''}`} aria-label="Now playing view" aria-pressed={rp === 'details'} onClick={() => setUi({ rightPanel: rp === 'details' ? null : 'details' })} disabled={!t} data-testid="np-view-toggle"><Icon name="nowplaying" /></button>
          <button className="icon-btn" aria-label="Lyrics" onClick={() => setUi({ npOpen: true })} disabled={!t}><Icon name="lyrics" /></button>
          <button className={`icon-btn ${rp === 'queue' ? 'on' : ''}`} aria-label="Queue" aria-pressed={rp === 'queue'} onClick={() => setUi({ rightPanel: rp === 'queue' ? null : 'queue' })} data-testid="queue-toggle"><Icon name="queue" /></button>
          <SleepButton />
          <ConnectButton />
          <VolumeControl />
          <button className="icon-btn" aria-label="Full screen" onClick={() => setUi({ npOpen: true })} disabled={!t}><Icon name="expand" /></button>
        </div>
        {s && <Mini s={s} />}
      </div>
      {children}
    </div>
  );
}
