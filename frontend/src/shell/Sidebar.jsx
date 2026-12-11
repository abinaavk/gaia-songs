import React, { useEffect, useMemo, useRef } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import Icon, { Logo } from '../components/Icon';
import Cover from '../components/Cover';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { useApi } from '../lib/hooks';
import { asList } from '../lib/paged';
import { openDialog, openMenu } from '../components/ContextMenu';
import { go } from '../lib/nav';
import { clamp } from '../lib/fmt';

const FILTERS = [['all', 'All'], ['playlists', 'Playlists'], ['albums', 'Albums'], ['artists', 'Artists']];
const MIN_W = 240, MAX_W = 480;

export default function Sidebar() {
  const collapsed = useStore(uiStore, (s) => s.sidebarCollapsed);
  const w = useStore(uiStore, (s) => s.sidebarW);
  const filter = useStore(uiStore, (s) => s.libFilter);
  const dialog = useStore(uiStore, (s) => s.dialog);
  const loc = useLocation();
  const pls = useApi('/api/playlists');
  const albums = useApi('/api/albums?limit=60&sort=added&order=desc');
  const artists = useApi('/api/artists?limit=60');
  // refresh playlists after dialogs close or when navigating between playlists
  useEffect(() => { if (!dialog) pls.reload(); }, [dialog, loc.pathname.startsWith('/playlist')]); // eslint-disable-line
  useEffect(() => {
    const f = () => pls.reload();
    window.addEventListener('gs:library', f);
    return () => window.removeEventListener('gs:library', f);
  }, []); // eslint-disable-line

  const items = useMemo(() => {
    const out = [{ key: 'liked', kind: 'playlists', to: '/liked', title: 'Liked Songs', sub: 'Playlist', icon: 'heart-fill', color: '#4c3fa8' }];
    asList(pls.data, 'playlists').forEach((p) => out.push({ key: `p${p.id}`, kind: 'playlists', to: `/playlist/${p.id}`, title: p.name || p.title, sub: `Playlist${p.track_count != null ? ` · ${p.track_count} songs` : ''}`, cover: p.cover_id, color: p.color }));
    asList(albums.data, 'albums').forEach((a) => out.push({ key: `a${a.id}`, kind: 'albums', to: `/album/${a.id}`, title: a.title, sub: `Album · ${a.album_artist?.name || a.album_artist || a.artist?.name || ''}`, cover: a.cover_id, color: a.color }));
    asList(artists.data, 'artists').forEach((a) => out.push({ key: `r${a.id}`, kind: 'artists', to: `/artist/${a.id}`, title: a.name, sub: 'Artist', cover: a.image_id, round: true }));
    return out.filter((i) => filter === 'all' || i.kind === filter);
  }, [pls.data, albums.data, artists.data, filter]);

  const drag = useRef(null);
  const onDown = (e) => { drag.current = { x: e.clientX, w }; e.currentTarget.setPointerCapture(e.pointerId); };
  const onMove = (e) => { if (drag.current) setUi({ sidebarW: clamp(drag.current.w + e.clientX - drag.current.x, MIN_W, MAX_W) }); };
  const onUp = () => { drag.current = null; };
  const onKey = (e) => {
    if (e.key === 'ArrowLeft') { e.preventDefault(); setUi({ sidebarW: clamp(w - 16, MIN_W, MAX_W) }); }
    if (e.key === 'ArrowRight') { e.preventDefault(); setUi({ sidebarW: clamp(w + 16, MIN_W, MAX_W) }); }
  };
  const createMenu = (e) => openMenu(e, [
    { label: 'Create a playlist', icon: 'plus', onClick: () => openDialog('playlistEdit', {}) },
    { label: 'Import M3U playlist', icon: 'upload', onClick: () => openDialog('importM3U') },
  ], { anchor: true });

  return (
    <nav className="sidebar" aria-label="Main" data-testid="sidebar">
      <div className="sb-top">
        <Link to="/" className="sb-logo" aria-label="Gaia Songs home"><Logo text={!collapsed} /></Link>
        <NavLink to="/" end className="nav-link" title="Home"><Icon name="home" size={24} /><span className="nav-text">Home</span></NavLink>
        <NavLink to="/search" className="nav-link" title="Search"><Icon name="search" size={24} /><span className="nav-text">Search</span></NavLink>
      </div>
      <div className="sb-lib">
        <div className="sb-lib-head">
          <NavLink to="/library" className="nav-link" title="Library"><Icon name="library" size={24} /><span className="nav-text">Library</span></NavLink>
          <button className="icon-btn sb-label" aria-label="Create playlist or import" aria-haspopup="menu" onClick={createMenu} data-testid="create-playlist"><Icon name="plus" /></button>
          <button className="icon-btn sb-label sb-collapse" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-pressed={collapsed} onClick={() => setUi({ sidebarCollapsed: !collapsed })} data-testid="sidebar-toggle"><Icon name={collapsed ? 'forward' : 'back'} /></button>
        </div>
        {collapsed && <button className="icon-btn sb-collapse" style={{ alignSelf: 'center' }} aria-label="Expand sidebar" title="Expand sidebar ([)" onClick={() => setUi({ sidebarCollapsed: false })}><Icon name="forward" /></button>}
        <div className="sb-filters" role="group" aria-label="Filter library">
          {FILTERS.map(([id, label]) => <button key={id} className={`chip ${filter === id ? 'on' : ''}`} aria-pressed={filter === id} onClick={() => setUi({ libFilter: id })}>{label}</button>)}
        </div>
        <ul className="sb-list" style={{ listStyle: 'none', margin: 0 }} aria-label="Library items">
          {items.map((it) => (
            <li key={it.key}>
              <NavLink to={it.to} className={({ isActive }) => `sb-item ${isActive ? 'active' : ''}`} title={it.title}>
                {it.icon ? <div className="cover" style={{ background: it.color, color: '#fff' }}><Icon name={it.icon} size="45%" /></div> : <Cover id={it.cover} color={it.color} round={it.round} size={96} icon={it.kind === 'playlists' ? 'playlist' : 'album'} />}
                <span className="meta" style={{ minWidth: 0 }}><span className="t ell" style={{ display: 'block' }}>{it.title}</span><span className="s ell" style={{ display: 'block' }}>{it.sub}</span></span>
              </NavLink>
            </li>
          ))}
          {items.length === 0 && <li className="muted sb-label" style={{ padding: 12 }}>Nothing here yet.</li>}
        </ul>
      </div>
      {!collapsed && <div className="sb-resizer" role="separator" aria-orientation="vertical" aria-label="Resize sidebar" aria-valuenow={w} aria-valuemin={MIN_W} aria-valuemax={MAX_W} tabIndex={0}
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onKeyDown={onKey} onDoubleClick={() => setUi({ sidebarW: 300 })} data-testid="sb-resizer" />}
    </nav>
  );
}
void go;
