import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Cover from './Cover';
import Icon from './Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, seekTo } from '../player/sync';
import { get } from '../lib/api';
import { parseLrc, activeLine } from '../player/lrc';
import { SeekBar, Transport, VolumeControl, LikeButton, ConnectButton, ArtistLinks, SleepButton, usePosition } from './PlayerParts';
import { useMedia } from '../lib/hooks';
import { useSwipe } from '../lib/swipe';

function Lyrics({ track }) {
  const [data, setData] = useState({ id: null, lrc: '', text: '', loading: true });
  const pos = usePosition(150);
  const box = useRef(null);
  const manual = useRef(0);
  const reduce = useMedia('(prefers-reduced-motion: reduce)');
  useEffect(() => {
    let live = true;
    setData({ id: track.id, lrc: '', text: '', loading: true });
    get(`/api/tracks/${track.id}/lyrics`).then((r) => { if (live) setData({ id: track.id, lrc: r?.lrc || '', text: r?.text || '', loading: false }); })
      .catch(() => { if (live) setData({ id: track.id, lrc: '', text: '', loading: false }); });
    return () => { live = false; };
  }, [track.id]);
  const lines = useMemo(() => parseLrc(data.lrc || (/\[\d+:\d+/.test(data.text) ? data.text : '')), [data]);
  const idx = lines.length ? activeLine(lines, pos + 150) : -1;
  useEffect(() => {
    if (idx < 0 || !box.current || Date.now() - manual.current < 3000) return;
    const el = box.current.children[idx];
    if (el) box.current.scrollTo({ top: el.offsetTop - box.current.clientHeight / 2 + el.clientHeight / 2, behavior: reduce ? 'auto' : 'smooth' });
  }, [idx, reduce]);
  if (data.loading) return <div className="lyrics plain" aria-busy="true"><p>Loading lyrics…</p></div>;
  if (lines.length) {
    return (
      <div className="lyrics" ref={box} onWheel={() => { manual.current = Date.now(); }} onTouchMove={() => { manual.current = Date.now(); }} data-testid="lyrics-synced" aria-label="Synced lyrics" role="list">
        {lines.map((l, i) => (
          <p key={i} role="listitem" className={i === idx ? 'on' : ''} aria-current={i === idx ? 'true' : undefined} tabIndex={0} onClick={() => seekTo(l.t)} onKeyDown={(e) => { if (e.key === 'Enter') seekTo(l.t); }}>{l.text || '♪'}</p>
        ))}
      </div>
    );
  }
  const plain = (data.text || '').trim();
  if (plain) return <div className="lyrics plain" data-testid="lyrics-plain" ref={box} style={{ padding: '10vh 0' }}>{plain.split(/\r?\n/).map((l, i) => <p key={i}>{l || ' '}</p>)}</div>;
  return <div className="lyrics plain" style={{ padding: 0, display: 'flex', alignItems: 'center' }}><p>No lyrics available for this track.</p></div>;
}

export default function NowPlaying() {
  const open = useStore(uiStore, (s) => s.npOpen);
  const s = useStore(playerStore, (x) => x.state);
  const rp = useStore(uiStore, (x) => x.rightPanel);
  const t = s?.track;
  const ref = useRef(null);
  // Swipe down to close on phones; not from the seek bar, volume or the lyrics, which scroll.
  const swipe = useSwipe({ down: () => setUi({ npOpen: false }) }, { ignore: 'input, [role="slider"], .np-lyr, .np-ctl' });
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === 'Escape' && !uiStore.get().menu && !uiStore.get().dialog && !uiStore.get().deviceMenu) setUi({ npOpen: false }); };
    window.addEventListener('keydown', onKey);
    ref.current && ref.current.querySelector('button')?.focus();
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  useEffect(() => { if (open && !t) setUi({ npOpen: false }); }, [open, t]);
  if (!open || !t) return null;
  return (
    <div className="np" role="dialog" aria-label="Now playing" aria-modal="false" ref={ref} style={{ '--npc': t.color || '#2a2a2a' }} data-testid="now-playing" {...swipe}>
      <div className="np-bg" aria-hidden="true" />
      <div className="np-inner">
        <div className="np-top">
          <button className="icon-btn" style={{ color: '#fff' }} onClick={() => setUi({ npOpen: false })} aria-label="Close now playing"><Icon name="chevdown" size={26} /></button>
          <div style={{ textAlign: 'center', minWidth: 0 }}>
            <div style={{ fontSize: 11, textTransform: 'uppercase', letterSpacing: '.08em', opacity: .8 }}>Playing from</div>
            <div style={{ fontWeight: 700 }} className="ell">{s.context?.title || t.album?.title || 'Your queue'}</div>
          </div>
          <div className="row" style={{ gap: 0 }}>
            <button className="icon-btn" style={{ color: '#fff' }} aria-label="Queue" onClick={() => { setUi({ rightPanel: rp === 'queue' ? null : 'queue', npOpen: false }); }}><Icon name="queue" /></button>
          </div>
        </div>
        <div className="np-body">
          <div className="np-art">
            <Cover id={t.cover_id} color={t.color} size={800} alt={`Cover of ${t.album?.title || t.title}`} />
            <div className="art-meta">
              <h1 className="ell">{t.title}</h1>
              <div style={{ opacity: .85 }} className="ell"><ArtistLinks track={t} />{t.album ? <> · <Link to={`/album/${t.album.id}`} onClick={() => setUi({ npOpen: false })}>{t.album.title}</Link></> : null}</div>
            </div>
          </div>
          <div className="np-lyr"><Lyrics track={t} /></div>
        </div>
        <div className="np-ctl">
          <SeekBar />
          <Transport big />
          <div className="np-extra">
            <LikeButton track={t} />
            <SleepButton />
            <ConnectButton />
            <VolumeControl />
          </div>
        </div>
      </div>
    </div>
  );
}
