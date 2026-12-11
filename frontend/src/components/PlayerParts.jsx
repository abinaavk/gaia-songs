import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import Icon from './Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, togglePlay, next, prev, seekTo, toggleShuffle, cycleRepeat, setVolume, toggleMute, deviceVolume, currentPosition, isActive, setSleep } from '../player/sync';
import { getEngine } from '../player/engine';
import { dur } from '../lib/fmt';
import { useLiked, toggleLike } from '../lib/likes';
import { openMenu } from './ContextMenu';

export function usePosition(interval = 250) {
  const [p, setP] = useState(0);
  const track = useStore(playerStore, (s) => s.state?.track);
  useEffect(() => {
    const f = () => setP(currentPosition());
    f();
    const t = setInterval(f, interval);
    return () => clearInterval(t);
  }, [interval, track?.id]);
  return p;
}

export const pct = (v, max) => `${max ? Math.min(100, Math.max(0, (v / max) * 100)) : 0}%`;

export function ArtistLinks({ track }) {
  const artists = track.artists && track.artists.length ? track.artists : track.artist ? [track.artist] : [];
  return <>{artists.map((a, i) => <React.Fragment key={a.id}>{i > 0 && ', '}<Link to={`/artist/${a.id}`}>{a.name}</Link></React.Fragment>)}</>;
}

export function SeekBar({ light }) {
  const track = useStore(playerStore, (s) => s.state?.track);
  const pos = usePosition();
  const [scrub, setScrub] = useState(null);
  const d = track?.duration_ms || 0;
  const v = scrub ?? pos;
  const commit = () => { if (scrub != null) { seekTo(scrub); setScrub(null); } };
  return (
    <div className="pl-seek">
      <span className="time" aria-hidden="true">{dur(v)}</span>
      <input type="range" className="range" min={0} max={d || 1} step={250} value={Math.min(v, d || 1)} disabled={!track}
        aria-label="Seek" aria-valuetext={`${dur(v)} of ${dur(d)}`} style={{ '--p': pct(v, d) }} data-testid="seek"
        onChange={(e) => setScrub(Number(e.target.value))} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
      <span className="time" aria-hidden="true">{dur(d)}</span>
    </div>
  );
}

export function Transport({ big }) {
  const s = useStore(playerStore, (x) => x.state);
  const buffering = useStore(playerStore, (x) => x.buffering);
  const playing = !!s?.is_playing && !!s?.track;
  const repeat = s?.repeat || 'off';
  return (
    <div className="pl-ctl">
      <button className={`icon-btn ${s?.shuffle ? 'on' : ''}`} aria-label="Shuffle" aria-pressed={!!s?.shuffle} onClick={toggleShuffle} data-testid="shuffle"><Icon name="shuffle" /></button>
      <button className="icon-btn" aria-label="Previous track" onClick={prev} disabled={!s?.track} data-testid="prev"><Icon name="prev" /></button>
      <button className="pl-play" aria-label={playing ? 'Pause' : 'Play'} onClick={togglePlay} disabled={!s?.track} data-testid="play-pause" style={big ? { width: 56, height: 56 } : undefined}>
        <Icon name={playing ? 'pause' : 'play'} size={big ? 26 : 18} />
        {buffering && playing && <span className="sr-only">Buffering</span>}
      </button>
      <button className="icon-btn" aria-label="Next track" onClick={next} disabled={!s?.track} data-testid="next"><Icon name="next" /></button>
      <button className={`icon-btn ${repeat !== 'off' ? 'on' : ''}`} aria-label={`Repeat: ${repeat}`} aria-pressed={repeat !== 'off'} onClick={cycleRepeat} data-testid="repeat"><Icon name={repeat === 'one' ? 'repeat1' : 'repeat'} /></button>
    </div>
  );
}

export function VolumeControl() {
  const v = useStore(playerStore, (s) => { const st = s.state; if (!st) return 60; const d = (st.devices || []).find((x) => x.id === st.active_device_id); return d && d.volume != null ? d.volume : st.volume ?? 60; });
  return (
    <div className="row" style={{ gap: 4 }}>
      <button className="icon-btn" aria-label={v === 0 ? 'Unmute' : 'Mute'} onClick={toggleMute}><Icon name={v === 0 ? 'mute' : 'volume'} /></button>
      <input type="range" className="range vol" min={0} max={100} value={v} aria-label="Volume" style={{ '--p': `${v}%` }} onChange={(e) => setVolume(Number(e.target.value))} data-testid="volume" />
    </div>
  );
}

export function LikeButton({ track, className = '' }) {
  const liked = useLiked(track);
  if (!track) return null;
  return <button className={`icon-btn ${liked ? 'on' : ''} ${className}`} aria-label={liked ? 'Remove from Liked Songs' : 'Save to Liked Songs'} aria-pressed={liked} onClick={() => toggleLike(track)} data-testid="like-current"><Icon name={liked ? 'heart-fill' : 'heart'} /></button>;
}

export function ConnectButton({ children }) {
  const open = useStore(uiStore, (s) => s.deviceMenu);
  const s = useStore(playerStore, (x) => x.state);
  const me = useStore(playerStore, (x) => x.deviceId);
  const remote = s && s.active_device_id && s.active_device_id !== me;
  return (
    <button className={`icon-btn ${remote ? 'on' : ''}`} aria-label="Connect to a device" aria-haspopup="dialog" aria-expanded={open} data-testid="connect-btn" onClick={(e) => { e.stopPropagation(); setUi({ deviceMenu: !open }); }}>
      <Icon name="devices" />{children}
    </button>
  );
}

export function sleepItems() {
  return [
    { header: 'Sleep timer' },
    ...[15, 30, 45, 60].map((m) => ({ label: `${m} minutes`, icon: 'moon', onClick: () => setSleep(m) })),
    { label: 'End of track', icon: 'moon', onClick: () => setSleep('end') },
    { label: 'Turn off timer', icon: 'close', onClick: () => setSleep(null) },
  ];
}
export function SleepButton({ className = '', children }) {
  const sl = useStore(playerStore, (s) => s.sleep);
  const eng = getEngine; void eng; void isActive; void deviceVolume;
  return <button className={`icon-btn ${sl ? 'on' : ''} ${className}`} aria-label="Sleep timer" aria-haspopup="menu" onClick={(e) => openMenu(e, sleepItems(), { anchor: true })}><Icon name="moon" />{children}</button>;
}
