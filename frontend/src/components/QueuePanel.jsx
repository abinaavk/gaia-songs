import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import Cover from './Cover';
import Icon, { Equalizer } from './Icon';
import { useStore } from '../lib/store';
import { uiStore, setUi } from '../lib/stores';
import { playerStore, removeFromQueue, moveInQueue, clearQueue, cmd } from '../player/sync';
import { ArtistLinks, LikeButton } from './PlayerParts';
import { get } from '../lib/api';
import { openMenu, trackMenuItems } from './ContextMenu';
import Tabs from './Tabs';

function ArtistCard({ id }) {
  const [a, setA] = useState(null);
  useEffect(() => { setA(null); if (id) get(`/api/artists/${id}`).then((r) => setA(r.artist || null)).catch(() => setA(null)); }, [id]);
  if (!a) return null;
  return (
    <Link to={`/artist/${a.id}`} className="np-card np-artist" data-testid="np-artist">
      <Cover id={a.image_id} round size={160} icon="user" />
      <span style={{ minWidth: 0 }}>
        <span className="np-card-h">About the artist</span>
        <span className="t ell" style={{ display: 'block' }}>{a.name}</span>
        <span className="s">{a.track_count} {a.track_count === 1 ? 'song' : 'songs'}</span>
        {a.bio && <span className="bio">{a.bio}</span>}
      </span>
    </Link>
  );
}

function Details({ track, nextUp, onOpenQueue }) {
  const [info, setInfo] = useState(null);
  useEffect(() => { setInfo(null); get(`/api/tracks/${track.id}`).then((r) => setInfo(r.info || {})).catch(() => setInfo({})); }, [track.id]);
  const rows = info ? [['Licence', info.licence], ['Credit', info.credit_text], ['Composer', info.composer], ['Label', info.label], ['Format', info.codec]].filter(([, v]) => v) : [];
  const artistId = (track.artists?.[0] || track.artist)?.id;
  return (
    <div className="np-detail" data-testid="np-details">
      <Cover id={track.cover_id} color={track.color} size={800} />
      <div className="row" style={{ alignItems: 'flex-start' }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <h2 className="ell">{track.title}</h2>
          <div className="muted ell"><ArtistLinks track={track} /></div>
        </div>
        <LikeButton track={track} />
      </div>
      {track.album && <div className="muted ell" style={{ fontSize: 13 }}><Link to={`/album/${track.album.id}`}>{track.album.title}</Link>{track.year ? ` · ${track.year}` : ''}</div>}
      {artistId && <ArtistCard id={artistId} />}
      {rows.length > 0 && <div className="np-card"><span className="np-card-h">Credits</span><dl>{rows.map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd>{v}</dd></React.Fragment>)}</dl></div>}
      <div className="np-card" data-testid="np-next">
        <div className="row"><span className="np-card-h" style={{ margin: 0 }}>Next in queue</span><span className="spacer" /><button className="btn btn-sm btn-ghost" onClick={onOpenQueue}>Open queue</button></div>
        {nextUp ? (
          <div className="qrow" style={{ padding: '6px 0 0' }}>
            <Cover id={nextUp.track.cover_id} color={nextUp.track.color} size={96} />
            <div className="ell" style={{ flex: 1 }}><div className="t ell">{nextUp.track.title}</div><div className="s ell">{(nextUp.track.artists?.length ? nextUp.track.artists : [nextUp.track.artist]).map((x) => x?.name).join(', ')}</div></div>
          </div>
        ) : <p className="muted" style={{ margin: '6px 0 0' }}>Nothing comes after this song.</p>}
      </div>
    </div>
  );
}

export default function QueuePanel() {
  const rp = useStore(uiStore, (s) => s.rightPanel);
  const s = useStore(playerStore, (x) => x.state);
  const [tab, setTab] = useState('queue');
  const [drag, setDrag] = useState(null);
  const [over, setOver] = useState(null);
  useEffect(() => { if (rp === 'details') setTab('details'); else if (rp === 'queue') setTab('queue'); }, [rp]);
  if (!rp) return null;
  const q = s?.queue || [];
  const idx = s?.queue_index ?? -1;
  const upcoming = q.map((e, i) => ({ e, i })).filter((x) => x.i > idx);
  const jump = async (e, i) => {
    if (i !== idx + 1) await moveInQueue(e.qid, idx + 1);
    cmd('next');
  };
  return (
    <aside className="rpanel" aria-label="Queue and details" data-testid="right-panel">
      <div className="rp-head">
        <Tabs tabs={[['details', 'Now playing'], ['queue', 'Queue']]} value={tab} onChange={(v) => { setTab(v); setUi({ rightPanel: v }); }} label="Right panel" />
        <button className="icon-btn" aria-label="Close panel" onClick={() => setUi({ rightPanel: null })}><Icon name="close" /></button>
      </div>
      <div className="rp-body">
        {tab === 'details' ? (s?.track ? <Details track={s.track} nextUp={upcoming[0]?.e} onOpenQueue={() => { setTab('queue'); setUi({ rightPanel: 'queue' }); }} /> : <p className="muted" style={{ padding: 16 }}>Nothing is playing.</p>) : (
          <>
            {s?.track && (<><h3 style={{ padding: '8px 8px', fontSize: 14 }} className="muted">Now playing</h3>
              <div className="qrow cur"><Cover id={s.track.cover_id} color={s.track.color} size={96} /><div className="ell" style={{ flex: 1 }}><div className="t ell">{s.track.title}</div><div className="s ell"><ArtistLinks track={s.track} /></div></div><Equalizer playing={!!s.is_playing} /></div></>)}
            <div className="row" style={{ padding: '12px 8px 4px' }}>
              <h3 style={{ fontSize: 14 }} className="muted">Next up</h3><span className="spacer" />
              {upcoming.length > 0 && <button className="btn btn-sm btn-ghost" onClick={clearQueue} data-testid="queue-clear">Clear queue</button>}
            </div>
            {upcoming.length === 0 && <p className="muted" style={{ padding: 8 }}>Your queue is empty. Add songs from any track menu with "Add to queue" or "Play next".</p>}
            <ul style={{ listStyle: 'none', margin: 0, padding: 0 }} data-testid="queue-list">
              {upcoming.map(({ e, i }) => (
                <li key={e.qid} className={`qrow ${over === e.qid ? 'drop-before' : ''}`} draggable
                  onDragStart={(ev) => { setDrag(e.qid); ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', e.track.title); }}
                  onDragOver={(ev) => { if (drag != null) { ev.preventDefault(); setOver(e.qid); } }}
                  onDragEnd={() => { setDrag(null); setOver(null); }}
                  onDrop={(ev) => { ev.preventDefault(); if (drag != null && drag !== e.qid) moveInQueue(drag, i > q.findIndex((x) => x.qid === drag) ? i : i); setDrag(null); setOver(null); }}
                  onContextMenu={(ev) => openMenu(ev, trackMenuItems(e.track))}>
                  <span className="drag-h" aria-hidden="true"><Icon name="drag" size={16} /></span>
                  <Cover id={e.track.cover_id} color={e.track.color} size={96} />
                  <button className="ell" style={{ flex: 1, textAlign: 'left' }} onClick={() => jump(e, i)} aria-label={`Play ${e.track.title}`}>
                    <div className="t ell">{e.track.title}</div><div className="s ell">{(e.track.artists?.length ? e.track.artists : [e.track.artist]).map((a) => a?.name).join(', ')}{e.source === 'queue' ? ' · Queued' : ''}</div>
                  </button>
                  <button className="icon-btn" aria-label={`Move ${e.track.title} up`} onClick={() => moveInQueue(e.qid, Math.max(idx + 1, i - 1))} disabled={i <= idx + 1} style={{ width: 28, height: 28 }}><Icon name="chevup" size={16} /></button>
                  <button className="icon-btn" aria-label={`Remove ${e.track.title} from queue`} onClick={() => removeFromQueue(e.qid)} style={{ width: 28, height: 28 }} data-testid="queue-remove"><Icon name="close" size={16} /></button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </aside>
  );
}
