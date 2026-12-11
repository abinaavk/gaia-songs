import React, { useEffect } from 'react';
import { Link } from 'react-router-dom';
import Cover from './Cover';
import Icon from './Icon';
import { setHeaderColor } from '../lib/stores';
import { playContext, playTracks } from '../player/sync';
import { openMenu, trackMenuItems } from './ContextMenu';
import { go } from '../lib/nav';

const nm = (x) => (x == null ? '' : typeof x === 'string' ? x : x.name || x.title || '');

export function Mosaic({ ids = [], color }) {
  const u = ids.filter(Boolean).slice(0, 4);
  if (u.length < 4) return <Cover id={u[0]} color={color} icon="playlist" />;
  return <div className="cover"><div className="mosaic">{u.map((id, i) => <Cover key={i} id={id} size={96} />)}</div></div>;
}

export function itemInfo(kind, it) {
  switch (kind) {
    case 'albums': return { to: `/album/${it.id}`, title: it.title, sub: [it.year, nm(it.album_artist) || nm(it.artist)].filter(Boolean).join(' · '), cover: it.cover_id, color: it.color, play: () => playContext('album', it.id, 0, it.title) };
    case 'artists': return { to: `/artist/${it.id}`, title: it.name, sub: 'Artist', cover: it.image_id ?? it.cover_id, color: it.color, round: true, play: () => playContext('artist', it.id, 0, it.name) };
    case 'playlists': if (it.type === 'likes' || it.id === 'liked') return { to: '/liked', title: it.name || 'Liked Songs', sub: it.track_count != null ? `${it.track_count} songs` : 'Playlist', cover: it.cover_id, color: '#4c3fa8', play: () => playContext('likes', 'liked', 0, 'Liked Songs') };
      return { to: `/playlist/${it.id}`, title: it.name || it.title, sub: it.description || (it.track_count != null ? `${it.track_count} songs` : 'Playlist'), cover: it.cover_id, covers: it.cover_ids || it.covers, color: it.color, play: () => playContext('playlist', it.id, 0, it.name || it.title) };
    case 'mixes': return { to: `/playlist/${it.id}`, title: it.title || it.name, sub: it.subtitle || it.description || 'Made for you', cover: it.cover_id, covers: it.cover_ids || it.covers, color: it.color, play: () => playContext(it.type || 'playlist', it.id, 0, it.title || it.name) };
    case 'genres': return { to: `/genre/${encodeURIComponent(it.name)}`, title: it.name, sub: it.count != null ? `${it.count} songs` : '', cover: null, color: it.color };
    default: return { to: it.album ? `/album/${it.album.id}` : '#', title: it.title, sub: nm(it.artist), cover: it.cover_id, color: it.color, track: it, play: () => playTracks([it], 0) };
  }
}

export function MediaCard({ kind, item }) {
  const f = itemInfo(kind, item);
  const onMenu = f.track ? (e) => openMenu(e, trackMenuItems(f.track)) : undefined;
  return (
    <div className="cardx" onContextMenu={onMenu} data-testid="media-card">
      <div className="cardx-art">
        {f.covers && f.covers.length >= 4 ? <Mosaic ids={f.covers} /> : <Cover id={f.cover} color={f.color} round={f.round} icon={kind === 'playlists' ? 'playlist' : 'album'} />}
        {f.play && <button className="fab" aria-label={`Play ${f.title}`} onClick={(e) => { e.preventDefault(); f.play(); }}><Icon name="play" size={20} /></button>}
      </div>
      <Link to={f.to} className="t ell" style={{ display: 'block' }} onClick={(e) => { if (f.to === '#') { e.preventDefault(); go('/'); } }}>
        <span className="ell" style={{ display: 'block' }}>{f.title}</span>
        <span className="sr-only"> ({kind.replace(/s$/, '')})</span>
      </Link>
      <div className="s">{f.sub}</div>
    </div>
  );
}

export function Shelf({ title, kind, items, to, scroll = false, id }) {
  if (!items || !items.length) return null;
  return (
    <section className="shelf" aria-labelledby={`sh-${id || title}`} data-testid="shelf">
      <div className="shelf-h"><h2 id={`sh-${id || title}`}>{to ? <Link to={to}>{title}</Link> : title}</h2></div>
      <div className={`cards ${scroll ? 'row-scroll' : ''}`}>
        {items.slice(0, scroll ? 30 : 12).map((it) => <MediaCard key={`${kind}-${it.id}`} kind={kind} item={it} />)}
      </div>
    </section>
  );
}

// Gradient header derived from cover colour
export function PageHeader({ kind, title, meta, cover, color, children, round }) {
  useEffect(() => { setHeaderColor(color || null); return () => setHeaderColor(null); }, [color]);
  return (
    <header className="page-hdr">
      {cover}
      <div style={{ minWidth: 0, flex: 1 }}>
        <div className="kind">{kind}</div>
        <h1 data-testid="page-title">{title}</h1>
        {meta && <div className="muted">{meta}</div>}
        {children}
      </div>
    </header>
  );
}

export function PlayButton({ onClick, label = 'Play', playing }) {
  return <button className="play-big" onClick={onClick} aria-label={playing ? 'Pause' : label} data-testid="play-all"><Icon name={playing ? 'pause' : 'play'} size={26} /></button>;
}
