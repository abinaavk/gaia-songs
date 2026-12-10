import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useApi, useDocTitle } from '../lib/hooks';
import { usePagedTracks, asList } from '../lib/paged';
import { Async, SkeletonShelf, Empty, ErrorState } from '../components/States';
import { MediaCard } from '../components/Cards';
import Tabs from '../components/Tabs';
import TrackTable from '../components/TrackTable';
import { playContext, playTracks } from '../player/sync';
import { openDialog, openMenu } from '../components/ContextMenu';
import { go } from '../lib/nav';
import Icon from '../components/Icon';

export function Songs() {
  const [sort, setSort] = useState({ key: 'title', order: 'asc' });
  const p = usePagedTracks('/api/tracks', { sort: sort.key, order: sort.order });
  const onSort = (key) => setSort((s) => (s.key === key ? { key, order: s.order === 'asc' ? 'desc' : 'asc' } : { key, order: 'asc' }));
  const onPlayIndex = (i) => {
    if (sort.key === 'title' && sort.order === 'asc') return playContext('library', 'all', i, 'Library');
    const list = []; let start = 0;
    for (let j = Math.max(0, i - 50); j < i + 450; j++) { const t = p.getTrack(j); if (!t) { if (j > i) break; continue; } if (j === i) start = list.length; list.push(t); }
    return playTracks(list, start);
  };
  if (p.error && p.total === 0) return <ErrorState error={p.error} />;
  return (
    <TrackTable total={p.total ?? 0} getTrack={p.getTrack} onRange={p.onRange} columns={['num', 'title', 'artist', 'album', 'year', 'duration']}
      sort={sort} onSort={onSort} onPlayIndex={onPlayIndex} showCover stickyTop={64}
      emptyMessage={p.total === 0 ? <Empty icon="album" title="No songs yet">Published songs will show up here.</Empty> : null} />
  );
}

export function SongsPage() {
  useDocTitle('Songs');
  return <div className="page"><h1 className="h-page">Songs</h1><Songs /></div>;
}

function Grid({ state, kind, keys, empty }) {
  return (
    <Async state={state} skeleton={<SkeletonShelf />} empty={(d) => (asList(d, ...keys).length ? null : empty)}>
      {(d) => <div className="cards">{asList(d, ...keys).map((it) => <MediaCard key={it.id ?? it.name} kind={kind} item={it} />)}</div>}
    </Async>
  );
}

function Playlists() {
  const state = useApi('/api/playlists');
  return (
    <>
      <div className="cards">
        <MediaCard kind="playlists" item={{ id: 'liked', type: 'likes', name: 'Liked Songs' }} />
        {asList(state.data, 'playlists').map((p) => <MediaCard key={p.id} kind="playlists" item={p} />)}
      </div>
      {state.error && <ErrorState error={state.error} onRetry={state.reload} />}
    </>
  );
}

function Genres() {
  const state = useApi('/api/genres');
  return (
    <Async state={state} skeleton={<SkeletonShelf />} empty={(d) => (asList(d).length ? null : <Empty icon="album" title="No genres yet">Genres appear once songs are tagged.</Empty>)}>
      {(d) => <div className="genre-grid">{asList(d).map((g) => <Link key={g.name} className="genre-tile" style={{ background: g.color }} to={`/genre/${encodeURIComponent(g.name)}`}>{g.name}<span className="sr-only"> ({g.count} songs)</span></Link>)}</div>}
    </Async>
  );
}

const TABS = [['playlists', 'Playlists'], ['albums', 'Albums'], ['artists', 'Artists'], ['genres', 'Genres'], ['songs', 'Songs']];

export default function Library() {
  useDocTitle('Your Library');
  const [sp, setSp] = useSearchParams();
  const tab = TABS.some((t) => t[0] === sp.get('tab')) ? sp.get('tab') : 'playlists';
  const albums = useApi(tab === 'albums' ? '/api/albums?limit=500&sort=title' : null);
  const artists = useApi(tab === 'artists' ? '/api/artists?limit=500' : null);
  const createMenu = (e) => openMenu(e, [
    { label: 'Create a playlist', icon: 'plus', onClick: () => openDialog('playlistEdit', { onSaved: (p) => go(`/playlist/${p.id || p.playlist?.id}`) }) },
    { label: 'Import M3U playlist', icon: 'upload', onClick: () => openDialog('importM3U') },
  ], { anchor: true });
  return (
    <div className="page">
      <div className="page-title-row" style={{ marginTop: 8 }}>
        <h1 className="h-page" style={{ margin: 0 }}>Your Library</h1>
        <span className="spacer" />
        <button className="btn btn-sm" onClick={createMenu} aria-haspopup="menu"><Icon name="plus" size={16} /> New</button>
      </div>
      <div style={{ marginTop: 16 }}><Tabs tabs={TABS} value={tab} onChange={(v) => setSp({ tab: v }, { replace: true })} label="Library sections" /></div>
      {tab === 'playlists' && <Playlists />}
      {tab === 'albums' && <Grid state={albums} kind="albums" keys={['albums']} empty={<Empty icon="album" title="No albums yet" />} />}
      {tab === 'artists' && <Grid state={artists} kind="artists" keys={['artists']} empty={<Empty icon="user" title="No artists yet" />} />}
      {tab === 'genres' && <Genres />}
      {tab === 'songs' && <Songs />}
    </div>
  );
}
