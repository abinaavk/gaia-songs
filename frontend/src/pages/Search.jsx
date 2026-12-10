import React from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useApi, useDocTitle } from '../lib/hooks';
import { qs, coverUrl } from '../lib/api';
import { Async, SkeletonRows, Empty } from '../components/States';
import { Shelf, itemInfo } from '../components/Cards';
import TrackTable from '../components/TrackTable';
import Cover from '../components/Cover';
import Icon from '../components/Icon';
import { playTracks, playContext } from '../player/sync';
import { asList } from '../lib/paged';

function Top({ top }) {
  if (!top || !top.item) return null;
  const kind = top.type === 'artist' ? 'artists' : top.type === 'album' ? 'albums' : 'tracks';
  const f = itemInfo(kind, top.item);
  return (
    <section aria-label="Top result">
      <h2 className="h-sec" style={{ marginTop: 0 }}>Top result</h2>
      <div className="hero-card" data-testid="top-result">
        <Cover id={f.cover} color={f.color} round={f.round} size={300} />
        <div style={{ minWidth: 0, flex: 1 }}>
          <Link to={f.to} style={{ fontSize: 22, fontWeight: 800 }} className="ell">{f.title}</Link>
          <div className="muted ell">{top.type === 'track' ? `Song · ${f.sub}` : top.type === 'artist' ? 'Artist' : `Album · ${f.sub}`}</div>
        </div>
        {f.play && <button className="play-big" aria-label={`Play ${f.title}`} onClick={f.play}><Icon name="play" size={24} /></button>}
      </div>
    </section>
  );
}

function Browse() {
  const g = useApi('/api/genres');
  return (
    <>
      <h2 className="h-sec" style={{ marginTop: 0 }}>Browse all</h2>
      <Async state={g} skeleton={<SkeletonRows n={4} />} empty={(d) => (asList(d).length ? null : <Empty icon="search" title="Search your library">Find songs, artists, albums and playlists.</Empty>)}>
        {(d) => (
          <div className="genre-grid">
            {asList(d).map((x) => <Link key={x.name} className="genre-tile" style={{ background: x.color }} to={`/genre/${encodeURIComponent(x.name)}`}>{x.name}</Link>)}
          </div>
        )}
      </Async>
    </>
  );
}

export default function Search() {
  const [sp] = useSearchParams();
  const q = (sp.get('q') || '').trim();
  useDocTitle(q ? `Search: ${q}` : 'Search');
  const state = useApi(q ? `/api/search${qs({ q })}` : null);
  return (
    <div className="page">
      {!q ? <Browse /> : (
        <Async state={state} skeleton={<SkeletonRows />}>
          {(d) => {
            const songs = d.songs || [];
            const none = !d.top && !songs.length && !(d.artists || []).length && !(d.albums || []).length && !(d.playlists || []).length;
            if (none) return <Empty icon="search" title={`No results for "${q}"`}>Check the spelling or try a different search.</Empty>;
            return (
              <>
                <div className="search-cols">
                  <Top top={d.top} />
                  {songs.length > 0 && (
                    <section aria-label="Songs">
                      <h2 className="h-sec" style={{ marginTop: 0 }}>Songs</h2>
                      <TrackTable tracks={songs.slice(0, 5)} columns={['title', 'duration']} showCover onPlayIndex={(i) => playTracks(songs, i)} />
                    </section>
                  )}
                </div>
                {songs.length > 5 && (
                  <section aria-label="All songs"><h2 className="h-sec">All songs</h2>
                    <TrackTable tracks={songs} columns={['num', 'title', 'album', 'duration']} showCover onPlayIndex={(i) => playTracks(songs, i)} /></section>
                )}
                <Shelf id="s-artists" title="Artists" kind="artists" items={d.artists} />
                <Shelf id="s-albums" title="Albums" kind="albums" items={d.albums} />
                <Shelf id="s-playlists" title="Playlists" kind="playlists" items={d.playlists} />
              </>
            );
          }}
        </Async>
      )}
    </div>
  );
}
void coverUrl; void playContext;
