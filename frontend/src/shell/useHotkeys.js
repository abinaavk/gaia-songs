import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, togglePlay, next, prev, seekBy, seekTo, setVolume, toggleMute, deviceVolume, toggleShuffle, cycleRepeat } from '../player/sync';
import { toggleLike } from '../lib/likes';
import { isTyping } from '../lib/shortcuts';

export default function useHotkeys() {
  const nav = useNavigate();
  useEffect(() => {
    let g = 0;
    const onKey = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); document.getElementById('global-search')?.focus(); }
        return;
      }
      if (e.key === 'Escape') {
        const u = uiStore.get();
        if (u.shortcutsOpen) setUi({ shortcutsOpen: false });
        return;
      }
      const el = document.activeElement;
      if (isTyping(el) || e.defaultPrevented) return;
      if (uiStore.get().dialog || uiStore.get().shortcutsOpen || uiStore.get().menu) { return; }
      const onControl = el && (el.tagName === 'BUTTON' || el.tagName === 'A' || el.getAttribute('role') === 'slider' || el.getAttribute('role') === 'tab' || el.getAttribute('role') === 'menuitem' || el.getAttribute('role') === 'separator');
      const track = playerStore.get().state?.track;
      const key = e.key;
      if (g && Date.now() - g < 1200) {
        g = 0;
        const k = key.toLowerCase();
        if (k === 'h') { nav('/'); e.preventDefault(); return; }
        if (k === 'l') { nav('/library'); e.preventDefault(); return; }
        if (k === 's') { nav('/search'); e.preventDefault(); return; }
      }
      switch (key) {
        case ' ': if (onControl) return; e.preventDefault(); togglePlay(); break;
        case '?': e.preventDefault(); setUi({ shortcutsOpen: true }); break;
        case '/': e.preventDefault(); document.getElementById('global-search')?.focus(); break;
        case 'ArrowRight': if (onControl && el.getAttribute('role') !== 'tab') return; if (track) { e.preventDefault(); seekBy(5000); } break;
        case 'ArrowLeft': if (onControl && el.getAttribute('role') !== 'tab') return; if (track) { e.preventDefault(); seekBy(-5000); } break;
        case 'ArrowUp': if (onControl) return; e.preventDefault(); setVolume(deviceVolume() + 5); break;
        case 'ArrowDown': if (onControl) return; e.preventDefault(); setVolume(deviceVolume() - 5); break;
        default: {
          const k = key.toLowerCase();
          if (k === 'g') g = Date.now();
          else if (k === 'n') next();
          else if (k === 'p') prev();
          else if (k === 'm') toggleMute();
          else if (k === 's') toggleShuffle();
          else if (k === 'r') cycleRepeat();
          else if (k === 'l' && track) toggleLike(track);
          else if (k === 'q') setUi({ rightPanel: uiStore.get().rightPanel === 'queue' ? null : 'queue' });
          else if (k === 'f' && track) setUi({ npOpen: !uiStore.get().npOpen });
          else if (k === '[') setUi({ sidebarCollapsed: !uiStore.get().sidebarCollapsed });
          else if (/^[0-9]$/.test(k) && track && track.duration_ms) seekTo(Math.round((track.duration_ms * Number(k)) / 10));
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [nav]);
}
