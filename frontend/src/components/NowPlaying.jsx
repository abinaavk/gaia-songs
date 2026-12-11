import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Cover from './Cover';
import Icon from './Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, seekTo, next, prev } from '../player/sync';
import { hashColor } from '../lib/fmt';
import { openMenu, trackMenuItems } from './ContextMenu';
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

// Caption under an icon in the phone action row (hidden on desktop, where the button's own label is enough).
const Cap = ({ children }) => <span className="np-act-label" aria-hidden="true">{children}</span>;

export default function NowPlaying() {
  const open = useStore(uiStore, (s) => s.npOpen);
  const s = useStore(playerStore, (x) => x.state);
  const rp = useStore(uiStore, (x) => x.rightPanel);
  const phone = useMedia('(max-width: 700px)');
  const t = s?.track;
  const ref = useRef(null);
  const lyrRef = useRef(null);
  const close = () => setUi({ npOpen: false });
  // Phones: swipe down on the header to close, left or right on the artwork to change track.
  const headSwipe = useSwipe({ down: close });
  const artSwipe = useSwipe({ left: () => next(), right: () => prev() });
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      const u = uiStore.get();
      if (u.menu || u.dialog || u.deviceMenu) return;
      if (u.rightPanel && window.matchMedia('(max-width: 700px)').matches) { setUi({ rightPanel: null }); return; }
      close();
    };
    window.addEventListener('keydown', onKey);
    ref.current && ref.current.querySelector('button')?.focus();
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  useEffect(() => { if (open && !t) close(); }, [open, t]);
  if (!open || !t) return null;
  // On a phone the queue opens as a sheet over this view; on a computer it opens in the side panel.
  const openQueue = () => (phone ? setUi({ rightPanel: 'queue' }) : setUi({ rightPanel: rp === 'queue' ? null : 'queue', npOpen: false }));
  const lyrics = (
    <section className="np-lyr" ref={lyrRef} aria-label="Lyrics">
      <h2 className="np-lyr-h">Lyrics</h2>
      <Lyrics track={t} />
    </section>
  );
  const from = s.context?.title || t.album?.title || 'Your queue';
  const stage = (
    <>
      <div className="np-top" {...(phone ? headSwipe : {})}>
        <button className="icon-btn" onClick={close} aria-label="Close now playing"><Icon name="chevdown" size={26} /></button>
        <div className="np-from"><small>Playing from</small><b className="ell">{from}</b></div>
        <button className="icon-btn" aria-label={`More options for ${t.title}`} aria-haspopup="menu" onClick={(e) => openMenu(e, trackMenuItems(t), { anchor: true, alignRight: true })}><Icon name="more" size={24} /></button>
      </div>
      <div className="np-body">
        <div className="np-art" {...(phone ? artSwipe : {})}>
          <Cover id={t.cover_id} color={t.color} size={800} alt={`Cover of ${t.album?.title || t.title}`} />
          <div className="np-title-row">
            <div className="art-meta">
              <h1 className="ell">{t.title}</h1>
              <div className="art-sub ell"><ArtistLinks track={t} />{t.album ? <> · <Link to={`/album/${t.album.id}`} onClick={close}>{t.album.title}</Link></> : null}</div>
            </div>
            <LikeButton track={t} />
          </div>
        </div>
        {!phone && lyrics}
      </div>
      <div className="np-ctl">
        <SeekBar />
        <Transport big />
        <div className="np-extra">
          <ConnectButton><Cap>Devices</Cap></ConnectButton>
          {phone && <button className="icon-btn" aria-label="Show lyrics" onClick={() => lyrRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })}><Icon name="lyrics" /><Cap>Lyrics</Cap></button>}
          <SleepButton><Cap>Sleep</Cap></SleepButton>
          <button className={`icon-btn ${rp === 'queue' ? 'on' : ''}`} aria-label="Queue" aria-pressed={rp === 'queue'} onClick={openQueue}><Icon name="queue" /><Cap>Queue</Cap></button>
          <div className="np-vol"><VolumeControl /></div>
        </div>
      </div>
    </>
  );
  return (
    <div className={`np ${s.is_playing ? '' : 'paused'}`} role="dialog" aria-label="Now playing" aria-modal="false" ref={ref} style={{ '--npc': t.color || hashColor(String(t.album?.id ?? t.cover_id ?? t.id)) }} data-testid="now-playing">
      <div className="np-bg" aria-hidden="true" />
      <div className="np-inner">
        {phone ? <><div className="np-stage">{stage}</div>{lyrics}</> : stage}
      </div>
    </div>
  );
}
