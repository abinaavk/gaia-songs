import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useApi, useDocTitle } from '../lib/hooks';
import { usePagedTracks } from '../lib/paged';
import { Async, Empty, ErrorState, SkeletonRows } from '../components/States';
import { PageHeader, PlayButton, Shelf, Mosaic } from '../components/Cards';
import Cover from '../components/Cover';
import Icon from '../components/Icon';
import TrackTable from '../components/TrackTable';
import { Confirm } from '../components/Modal';
import { openDialog } from '../components/ContextMenu';
import { playContext, playTracks, addToQueue, playerStore } from '../player/sync';
import { useStore } from '../lib/store';
import { del, patch, post } from '../lib/api';
import { toast, toastError } from '../lib/stores';
import { durLong, plural, hashColor } from '../lib/fmt';

const nm = (x) => (x == null ? '' : typeof x === 'string' ? x : x.name || x.title || '');

function useIsPlayingContext(type, id) {
  return useStore(playerStore, (s) => {
    const c = s.state?.context;
    return !!(c && c.type === type && String(c.id) === String(id) && s.state.is_playing);
  });
}

export function Album() {
  const { id } = useParams();
  const state = useApi(`/api/albums/${id}`);
  useDocTitle(state.data?.album?.title);
  return (
    <div>
      <Async state={state} skeleton={<div className="page"><SkeletonRows /></div>}>
        {(d) => <AlbumView d={d} />}
      </Async>
    </div>
  );
}

function AlbumView({ d }) {
  const a = d.album;
  const discs = d.discs || [];
  const all = discs.flatMap((x) => x.tracks);
  const playing = useIsPlayingContext('album', a.id);
  let offset = 0;
  return (
    <>
              <PageHeader kind="Album" title={a.title} color={a.color} cover={<Cover id={a.cover_id} color={a.color} size={300} alt={`Cover of ${a.title}`} />}
                meta={<>{a.artist ? <Link to={`/artist/${a.artist.id}`}><strong>{a.artist.name}</strong></Link> : null}{[a.year, plural(all.length, 'song'), durLong(a.duration_ms)].filter(Boolean).map((x) => <span key={x}> · {x}</span>)}</>} />
              <div className="actions">
                <PlayButton onClick={() => playContext('album', a.id, 0, a.title)} playing={playing} />
                <button className="btn" onClick={() => addToQueue(all)}>Add to queue</button>
              </div>
              <div className="page">
                {discs.map((dc) => {
                  const start = offset; offset += dc.tracks.length;
                  return (
                    <section key={dc.disc_no} aria-label={`Disc ${dc.disc_no}`}>
                      {discs.length > 1 && <h2 className="h-sec"><Icon name="album" size={18} /> Disc {dc.disc_no}</h2>}
                      <TrackTable tracks={dc.tracks} columns={['num', 'title', 'plays', 'duration']} onPlayIndex={(i) => playContext('album', a.id, start + i, a.title)} stickyTop={64} />
                    </section>
                  );
                })}
              </div>
    </>
  );
}

export function Artist() {
  const { id } = useParams();
  const state = useApi(`/api/artists/${id}`);
  useDocTitle(state.data?.artist?.name);
  return (
    <div>
      <Async state={state} skeleton={<div className="page"><SkeletonRows /></div>}>
        {(d) => {
          const a = d.artist;
          const top = d.top_tracks || [];
          return (
            <>
              <PageHeader kind="Artist" title={a.name} round meta={a.track_count != null ? plural(a.track_count, 'song') : null}
                cover={<Cover id={a.image_id} round size={300} alt={a.name} />} />
              <div className="actions"><PlayButton onClick={() => playContext('artist', a.id, 0, a.name)} /></div>
              <div className="page">
                {top.length > 0 && (
                  <section aria-label="Popular"><h2 className="h-sec" style={{ marginTop: 0 }}>Popular</h2>
                    <TrackTable tracks={top} columns={['num', 'title', 'album', 'duration']} showCover onPlayIndex={(i) => playTracks(top, i)} stickyTop={64} /></section>
                )}
                <div style={{ marginTop: 24 }}>
                  <Shelf id="ar-albums" title="Albums" kind="albums" items={d.albums} />
                  <Shelf id="ar-appears" title="Appears on" kind="albums" items={d.appears_on} />
                </div>
                {a.bio && <section><h2 className="h-sec">About</h2><p className="bio">{a.bio}</p></section>}
              </div>
            </>
          );
        }}
      </Async>
    </div>
  );
}

export function Playlist() {
  const { id } = useParams();
  const isMix = /^(genre|decade):/.test(decodeURIComponent(id));
  return isMix ? <Mix id={decodeURIComponent(id)} /> : <PlaylistView id={id} />;
}

function Mix({ id }) {
  const state = useApi(`/api/mixes/${encodeURIComponent(id)}`);
  useDocTitle(state.data?.title);
  return (
    <Async state={state} skeleton={<div className="page"><SkeletonRows /></div>}>
      {(d) => {
        const ts = d.tracks || [];
        return (
          <>
            <PageHeader kind="Made for you" title={d.title} meta={plural(ts.length, 'song')} color={hashColor(id)} cover={<Mosaic ids={ts.map((t) => t.cover_id)} />} />
            <div className="actions"><PlayButton onClick={() => playContext('mix', id, 0, d.title)} /></div>
            <div className="page"><TrackTable tracks={ts} columns={['num', 'title', 'album', 'duration']} showCover context={{ type: 'mix', id, title: d.title }} stickyTop={64} /></div>
          </>
        );
      }}
    </Async>
  );
}

function PlaylistView({ id }) {
  const nav = useNavigate();
  const state = useApi(`/api/playlists/${id}`);
  const [confirm, setConfirm] = useState(false);
  const [order, setOrder] = useState(null);
  const d = state.data;
  useDocTitle(d?.playlist?.name);
  useEffect(() => { setOrder(null); }, [d]);
  const tracks = order || d?.tracks || [];
  const playing = useIsPlayingContext('playlist', id);
  if (state.loading && !d) return <div className="page"><SkeletonRows /></div>;
  if (state.error) return <div className="page"><ErrorState error={state.error} onRetry={state.reload} /></div>;
  if (!d) return null;
  const p = d.playlist || d;
  const mine = p.mine !== false;
  const canReorder = mine && !p.is_smart;
  const reload = () => { state.reload(); window.dispatchEvent(new CustomEvent('gs:library')); };
  const onReorder = async (from, to) => {
    const next = tracks.slice();
    const [m] = next.splice(from, 1);
    next.splice(to, 0, m);
    setOrder(next);
    const body = to < next.length - 1 ? { before_id: next[to + 1].entry_id } : { after_id: next[to - 1].entry_id };
    try { await patch(`/api/playlists/${p.id}/tracks/${m.entry_id}`, body); } catch (e) { toastError(e); setOrder(null); state.reload(); }
  };
  const remove = async () => {
    try { await del(`/api/playlists/${p.id}`); toast('Playlist deleted'); window.dispatchEvent(new CustomEvent('gs:library')); nav('/library'); } catch (e) { toastError(e); }
  };
  const duplicate = async () => {
    try { const r = await post(`/api/playlists/${p.id}/duplicate`); toast('Playlist duplicated'); window.dispatchEvent(new CustomEvent('gs:library')); nav(`/playlist/${r.id || r.playlist?.id}`); } catch (e) { toastError(e); }
  };
  return (
    <>
      <PageHeader kind={p.is_smart ? 'Smart playlist' : 'Playlist'} title={p.name} color={hashColor(p.name || '')}
        meta={<>{p.description ? <div>{p.description}</div> : null}{plural(tracks.length, 'song')}{p.duration_ms ? ` · ${durLong(p.duration_ms)}` : ''}</>}
        cover={p.cover_id ? <Cover id={p.cover_id} size={300} icon="playlist" /> : <Mosaic ids={tracks.map((t) => t.cover_id)} />} />
      <div className="actions">
        <PlayButton onClick={() => playContext('playlist', p.id, 0, p.name)} playing={playing} />
        {mine && <button className="btn" onClick={() => openDialog('playlistEdit', { playlist: p, onSaved: reload })}>Edit</button>}
        <button className="btn" onClick={duplicate}>Duplicate</button>
        <a className="btn" href={`/api/playlists/${p.id}/export.m3u`} download>Export M3U</a>
        {mine && <button className="btn btn-danger" onClick={() => setConfirm(true)}>Delete</button>}
      </div>
      <div className="page">
        {tracks.length === 0 ? <Empty icon="playlist" title="This playlist is empty">{p.is_smart ? 'No tracks match the rules yet.' : 'Use "Add to playlist" from any song menu.'}</Empty> : (
          <TrackTable tracks={tracks} columns={['num', 'title', 'album', 'duration']} showCover context={{ type: 'playlist', id: p.id, title: p.name }}
            reorderable={canReorder} onReorder={onReorder} stickyTop={64}
            menuCtx={mine && !p.is_smart ? (i, t) => ({ playlist: p.id, entryId: t.entry_id, onChanged: reload }) : undefined} />
        )}
      </div>
      {confirm && <Confirm title="Delete playlist?" message={`"${p.name}" will be permanently deleted.`} confirmLabel="Delete" danger onConfirm={remove} onClose={() => setConfirm(false)} />}
    </>
  );
}

function PagedList({ path, params, kind, title, color, cover, context, emptyTitle, emptyText }) {
  const p = usePagedTracks(path, params);
  const playing = useIsPlayingContext(context.type, context.id);
  useDocTitle(title);
  const onPlayIndex = (i) => playContext(context.type, context.id, i, title);
  return (
    <>
      <PageHeader kind={kind} title={title} color={color} cover={cover} meta={p.total != null ? plural(p.total, 'song') : null} />
      <div className="actions"><PlayButton onClick={() => playContext(context.type, context.id, 0, title)} playing={playing} label="Play" /></div>
      <div className="page">
        {p.error && p.total === 0 ? <ErrorState error={p.error} /> : (
          <TrackTable total={p.total ?? 0} getTrack={p.getTrack} onRange={p.onRange} columns={['num', 'title', 'album', 'duration']} showCover onPlayIndex={onPlayIndex} stickyTop={64}
            emptyMessage={p.total === 0 ? <Empty icon="heart" title={emptyTitle}>{emptyText}</Empty> : null} />
        )}
      </div>
    </>
  );
}

export function Liked() {
  return <PagedList path="/api/likes" params={{}} kind="Playlist" title="Liked Songs" color="#4c3fa8" context={{ type: 'likes', id: 'liked' }}
    cover={<div className="cover" style={{ background: '#4c3fa8', color: '#fff' }}><Icon name="heart-fill" size="45%" /></div>}
    emptyTitle="Songs you like will appear here" emptyText="Save songs by tapping the heart." />;
}

export function Genre() {
  const { name } = useParams();
  const g = decodeURIComponent(name);
  const color = useMemo(() => hashColor(g), [g]);
  return <PagedList key={g} path={`/api/genres/${encodeURIComponent(g)}`} params={{}} kind="Genre" title={g} color={color} context={{ type: 'genre', id: g }}
    cover={<div className="cover" style={{ background: color, color: '#fff' }}><Icon name="album" size="45%" /></div>}
    emptyTitle="No songs in this genre" emptyText="Nothing has been published under this genre yet." />;
}
