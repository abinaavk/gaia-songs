import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { uiStore, setUi, authStore } from '../lib/stores';
import { useStore } from '../lib/store';
import { isLiked, toggleLike } from '../lib/likes';
import { addToQueue } from '../player/sync';
import { go } from '../lib/nav';
import Icon from './Icon';
import { downloadTrack, isDownloaded, removeDownload } from '../lib/offline';
import { toast, toastError } from '../lib/stores';
import { del } from '../lib/api';

export function openDialog(kind, props = {}) { uiStore.set({ dialog: { kind, props }, menu: null }); }
export function closeDialog() { uiStore.set({ dialog: null }); }
export function closeMenu() { if (uiStore.get().menu) uiStore.set({ menu: null }); }

export function openMenu(e, items, opts = {}) {
  e.preventDefault();
  e.stopPropagation();
  let x = e.clientX, y = e.clientY;
  if ((!x && !y) || opts.anchor) {
    const r = e.currentTarget.getBoundingClientRect();
    x = opts.alignRight ? r.right - 220 : r.left; y = r.bottom;
  }
  uiStore.set({ menu: { x, y, items, returnFocus: document.activeElement } });
}

export function trackMenuItems(track, ctx = {}) {
  const user = authStore.get().user;
  const liked = isLiked(track);
  const artists = track.artists && track.artists.length ? track.artists : track.artist ? [track.artist] : [];
  const items = [
    { label: 'Play next', icon: 'queue', onClick: () => addToQueue([track], true) },
    { label: 'Add to queue', icon: 'list', onClick: () => addToQueue([track], false) },
    { hr: true },
    { label: liked ? 'Remove from Liked Songs' : 'Save to Liked Songs', icon: liked ? 'heart-fill' : 'heart', onClick: () => toggleLike(track) },
    { label: 'Add to playlist…', icon: 'plus', onClick: () => openDialog('addToPlaylist', { tracks: [track] }) },
  ];
  if (ctx.playlist && ctx.entryId != null) {
    items.push({
      label: 'Remove from this playlist', icon: 'trash',
      onClick: async () => { try { await del(`/api/playlists/${ctx.playlist}/tracks/${ctx.entryId}`); toast('Removed from playlist'); ctx.onChanged && ctx.onChanged(); } catch (e) { toastError(e); } },
    });
  }
  items.push({ hr: true });
  artists.forEach((a) => items.push({ label: artists.length > 1 ? `Go to artist: ${a.name}` : 'Go to artist', icon: 'user', onClick: () => go(`/artist/${a.id}`) }));
  if (track.album) items.push({ label: 'Go to album', icon: 'album', onClick: () => go(`/album/${track.album.id}`) });
  items.push({ hr: true });
  if (isDownloaded(track.id)) items.push({ label: 'Remove download', icon: 'offline', onClick: () => removeDownload(track.id).then(() => toast('Download removed')) });
  else items.push({ label: 'Download for offline', icon: 'download', onClick: async () => { try { toast('Downloading…'); await downloadTrack(track, undefined); toast('Available offline'); } catch (e) { toastError(e); } } });
  items.push({ label: 'Track info', icon: 'info', onClick: () => openDialog('trackInfo', { track }) });
  if (user && user.role === 'admin') items.push({ label: 'Edit in admin', icon: 'edit', onClick: () => go(`/admin/tracks?edit=${track.id}`) });
  return items;
}

export default function ContextMenu() {
  const menu = useStore(uiStore, (s) => s.menu);
  const ref = useRef(null);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  useLayoutEffect(() => {
    if (!menu || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    setPos({ left: Math.max(4, Math.min(menu.x, window.innerWidth - r.width - 4)), top: Math.max(4, Math.min(menu.y, window.innerHeight - r.height - 4)) });
    const first = ref.current.querySelector('button, a');
    first && first.focus();
  }, [menu]);
  useEffect(() => {
    if (!menu) return undefined;
    const close = () => { closeMenu(); };
    const onKey = (e) => {
      if (e.key === 'Escape') { closeMenu(); menu.returnFocus && menu.returnFocus.focus && menu.returnFocus.focus(); }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const els = [...ref.current.querySelectorAll('button')];
        const i = els.indexOf(document.activeElement);
        els[(i + (e.key === 'ArrowDown' ? 1 : -1) + els.length) % els.length].focus();
      }
    };
    const onDown = (e) => { if (ref.current && !ref.current.contains(e.target)) close(); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('mousedown', onDown);
    window.addEventListener('blur', close);
    window.addEventListener('resize', close);
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener('mousedown', onDown); window.removeEventListener('blur', close); window.removeEventListener('resize', close); };
  }, [menu]);
  if (!menu) return null;
  return (
    <div className="menu" role="menu" ref={ref} style={{ left: pos.left, top: pos.top }} data-testid="context-menu">
      {menu.items.map((it, i) => it.hr ? <hr key={i} /> : it.header ? <div className="grp" key={i}>{it.header}</div> : (
        <button key={i} role="menuitem" onClick={() => { closeMenu(); it.onClick && it.onClick(); }}>
          {it.icon && <Icon name={it.icon} size={18} />}<span>{it.label}</span>
        </button>
      ))}
    </div>
  );
}
