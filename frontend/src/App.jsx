import React, { Suspense, lazy, useEffect, useRef } from 'react';
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { useStore } from './lib/store';
import { authStore, loadAuth, uiStore, setUi } from './lib/stores';
import { setNavigate } from './lib/nav';
import { startPlayer, stopPlayer, playerStore } from './player/sync';
import { hashColor } from './lib/fmt';
import { useMedia } from './lib/hooks';
import Sidebar from './shell/Sidebar';
import TopBar from './shell/TopBar';
import TabBar from './shell/TabBar';
import ShortcutsDialog from './shell/ShortcutsDialog';
import useHotkeys from './shell/useHotkeys';
import PlayerBar from './components/PlayerBar';
import QueuePanel from './components/QueuePanel';
import NowPlaying from './components/NowPlaying';
import DevicePicker from './components/DevicePicker';
import ContextMenu from './components/ContextMenu';
import Dialogs from './components/Dialogs';
import Toasts from './components/Toasts';
import { Empty, SkeletonRows } from './components/States';
import { Login, Register, Forgot, ResetPassword } from './pages/Auth';
import Home from './pages/Home';
import Search from './pages/Search';
import Library, { SongsPage } from './pages/Library';
import { Album, Artist, Playlist, Liked, Genre } from './pages/Detail';
import Account from './pages/Account';
import Settings from './pages/Settings';
import Stats from './pages/Stats';
import Wrapped from './pages/Wrapped';
import Activity from './pages/Activity';
import Contribute from './pages/Contribute';

const AdminRoutes = lazy(() => import('./pages/admin/AdminRoutes'));

function NotFound() {
  return <div className="page"><Empty icon="warn" title="Page not found">That page does not exist.</Empty></div>;
}

function Shell() {
  const loc = useLocation();
  const user = useStore(authStore, (s) => s.user);
  const collapsed = useStore(uiStore, (s) => s.sidebarCollapsed);
  const sbw = useStore(uiStore, (s) => s.sidebarW);
  const rp = useStore(uiStore, (s) => s.rightPanel);
  const hdr = useStore(uiStore, (s) => s.headerColor);
  const shortcuts = useStore(uiStore, (s) => s.shortcutsOpen);
  const amb = useStore(playerStore, (s) => { const t = s.state?.track; return t ? (t.color || hashColor(String(t.album?.id ?? t.cover_id ?? t.id))) : null; });
  const phone = useMedia('(max-width: 700px)');
  const scroller = useRef(null);
  useHotkeys();
  // The queue opens as a full sheet on phones; don't bring back a sheet left open in an earlier visit.
  useEffect(() => { if (phone && uiStore.get().rightPanel) setUi({ rightPanel: null }); }, []); // eslint-disable-line
  useEffect(() => { if (scroller.current) scroller.current.scrollTop = 0; }, [loc.pathname]);
  const isAdmin = user && user.role === 'admin';
  // --amb: the playing track's artwork colour, used to tint the player, queue and page headers.
  const style = { '--sb-w': `${collapsed ? 84 : sbw}px`, '--rp-w': rp ? '360px' : '0px', ...(amb ? { '--amb': amb } : {}) };
  return (
    <div className={`app ${collapsed ? 'sb-collapsed' : ''} ${amb ? '' : 'no-track'}`} style={style}>
      <a className="skip" href="#main">Skip to content</a>
      <Sidebar />
      <main className="main" id="main" tabIndex={-1}>
        <div className="main-scroll" ref={scroller} style={{ '--hdr': hdr || 'transparent' }}>
          <TopBar />
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/search" element={<Search />} />
            <Route path="/library" element={<Library />} />
            <Route path="/songs" element={<SongsPage />} />
            <Route path="/liked" element={<Liked />} />
            <Route path="/album/:id" element={<Album />} />
            <Route path="/artist/:id" element={<Artist />} />
            <Route path="/playlist/liked" element={<Navigate to="/liked" replace />} />
            <Route path="/playlist/:id" element={<Playlist />} />
            <Route path="/genre/:name" element={<Genre />} />
            <Route path="/account" element={<Account />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/stats" element={<Stats />} />
            <Route path="/wrapped" element={<Wrapped />} />
            <Route path="/activity" element={<Activity />} />
            <Route path="/contribute" element={<Contribute />} />
            <Route path="/admin/*" element={isAdmin ? <Suspense fallback={<div className="page"><SkeletonRows /></div>}><AdminRoutes /></Suspense> : <div className="page"><Empty icon="shield" title="Admins only">You do not have access to this area.</Empty></div>} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </div>
      </main>
      {rp && phone && <div className="sheet-back" aria-hidden="true" onClick={() => setUi({ rightPanel: null })} />}
      {rp && <QueuePanel />}
      <PlayerBar><TabBar /></PlayerBar>
      <NowPlaying />
      <DevicePicker />
      <ContextMenu />
      <Dialogs />
      {shortcuts && <ShortcutsDialog />}
    </div>
  );
}

function Gate() {
  const { loaded, user } = useStore(authStore, (s) => ({ loaded: s.loaded, user: s.user }));
  const loc = useLocation();
  useEffect(() => {
    if (!user) return undefined;
    startPlayer();
    return undefined;
  }, [user]);
  useEffect(() => { if (loaded && !user) stopPlayer(); }, [loaded, user]);
  if (!loaded) return <div className="auth-wrap" role="status" aria-label="Loading"><SkeletonRows n={3} /></div>;
  if (!user) return <Navigate to={`/login${loc.pathname !== '/' ? `?next=${encodeURIComponent(loc.pathname + loc.search)}` : ''}`} replace />;
  return <Shell />;
}

export default function App() {
  const nav = useNavigate();
  useEffect(() => { setNavigate((p) => nav(p)); }, [nav]);
  useEffect(() => { loadAuth(); }, []);
  useEffect(() => {
    const f = () => authStore.set({ user: null });
    window.addEventListener('gs:unauthorized', f);
    return () => window.removeEventListener('gs:unauthorized', f);
  }, []);
  return (
    <>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot-password" element={<Forgot />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/*" element={<Gate />} />
      </Routes>
      <Toasts />
    </>
  );
}
