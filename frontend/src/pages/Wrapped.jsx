import React, { useState, useMemo, useRef, useEffect, useCallback } from 'react';
import { useApi, useDocTitle } from '../lib/hooks';
import { qs } from '../lib/api';
import { dateOnly, plural } from '../lib/fmt';
import Cover from '../components/Cover';
import Icon from '../components/Icon';
import { Async, Skeleton, Empty } from '../components/States';
import './pages.css';

const arr = (x) => (Array.isArray(x) ? x : x && Array.isArray(x.items) ? x.items : []);
const pick = (o, ...keys) => { for (const k of keys) if (o && o[k] != null) return o[k]; return null; };

function normTrack(it) {
  if (!it) return null;
  const t = it.track || it.song || it;
  if (!t || (t.id == null && !t.title)) return null;
  return {
    id: t.id, title: t.title || 'Unknown track',
    artist: (t.artist && t.artist.name) || (typeof t.artist === 'string' ? t.artist : '') || (t.artists && t.artists[0] && t.artists[0].name) || '',
    cover_id: t.cover_id ?? null, color: t.color || null,
    plays: it.plays ?? it.play_count ?? null, ts: it.ts ?? it.played_at ?? it.date ?? null,
  };
}
function normArtist(a) {
  if (!a) return null;
  const b = a.artist || a;
  if (typeof b === 'string') return { name: b, image: null, plays: null };
  return { id: b.id, name: b.name || 'Unknown', image: b.image_id ?? b.cover_id ?? a.image_id ?? a.cover_id ?? null, plays: a.plays ?? a.play_count ?? null };
}
function normGenre(g) { return typeof g === 'string' ? g : (g && (g.genre || g.name)) || null; }

function buildModel(d) {
  const tracks = arr(pick(d, 'top_tracks', 'top_songs', 'tracks', 'songs')).map(normTrack).filter(Boolean);
  const artists = arr(pick(d, 'top_artists', 'artists')).map(normArtist).filter(Boolean);
  const genres = arr(pick(d, 'top_genres', 'genres')).map(normGenre).filter(Boolean);
  let minutes = pick(d, 'minutes', 'total_minutes');
  if (minutes == null) { const ms = pick(d, 'total_ms', 'ms'); if (ms != null) minutes = Math.round(ms / 60000); }
  const bd = pick(d, 'busiest_day', 'top_day');
  const busiest = bd ? (typeof bd === 'string' ? { day: bd } : { day: bd.day || bd.date, minutes: bd.minutes ?? (bd.ms != null ? Math.round(bd.ms / 60000) : null), plays: bd.plays ?? null }) : null;
  const st = pick(d, 'streak', 'longest_streak');
  const streak = st == null ? null : typeof st === 'object' ? (st.days ?? st.length ?? st.count ?? null) : st;
  return {
    tracks, artists, genres, minutes: minutes == null ? null : Number(minutes), busiest, streak,
    first: normTrack(pick(d, 'first_song', 'first_track')), last: normTrack(pick(d, 'last_song', 'last_track')),
  };
}

const GRAD = [
  'linear-gradient(160deg,#7c3aed,#db2777)', 'linear-gradient(160deg,#0ea5e9,#6366f1)', 'linear-gradient(160deg,#f97316,#e11d48)',
  'linear-gradient(160deg,#10b981,#0e7490)', 'linear-gradient(160deg,#f59e0b,#b91c1c)', 'linear-gradient(160deg,#6366f1,#0f766e)',
  'linear-gradient(160deg,#ec4899,#7c3aed)', 'linear-gradient(160deg,#14b8a6,#2563eb)', 'linear-gradient(160deg,#a21caf,#1e3a8a)',
];

function cardsFor(m, year) {
  const c = [];
  c.push({ key: 'intro', label: 'Introduction', body: (<><p className="w-kicker">Gaia Wrapped</p><h2>Your {year} in music</h2><p>Let us look back at what you played.</p></>) });
  if (m.minutes != null) c.push({ key: 'minutes', label: 'Total minutes', body: (<><p className="w-kicker">You listened for</p><div className="big" data-testid="wrapped-minutes">{m.minutes.toLocaleString()}</div><h2>minutes</h2><p>That is about {plural(Math.max(1, Math.round(m.minutes / 60)), 'hour')} of music.</p></>) });
  if (m.tracks[0]) { const t = m.tracks[0]; c.push({ key: 'song', label: 'Top song', body: (<><p className="w-kicker">Your number one song</p><Cover id={t.cover_id} color={t.color} size={300} className="w-cover" label={t.title} /><h2>{t.title}</h2><p>{t.artist}{t.plays ? ` · ${plural(t.plays, 'play')}` : ''}</p></>) }); }
  if (m.tracks.length > 1) c.push({ key: 'songs', label: 'Top songs', body: (<><p className="w-kicker">Top songs</p><ol className="w-list">{m.tracks.slice(0, 5).map((t, i) => <li key={i}><span className="w-n">{i + 1}</span><span className="w-t"><b>{t.title}</b><small>{t.artist}</small></span></li>)}</ol></>) });
  if (m.artists[0]) { const a = m.artists[0]; c.push({ key: 'artist', label: 'Top artist', body: (<><p className="w-kicker">Your top artist</p><Cover id={a.image} round size={300} className="w-cover" label={a.name} /><h2>{a.name}</h2>{a.plays ? <p>{plural(a.plays, 'play')}</p> : null}{m.artists.length > 1 && <p className="w-sub">Also: {m.artists.slice(1, 5).map((x) => x.name).join(', ')}</p>}</>) }); }
  if (m.genres.length) c.push({ key: 'genres', label: 'Top genres', body: (<><p className="w-kicker">You lived in these genres</p><ol className="w-list">{m.genres.slice(0, 5).map((g, i) => <li key={i}><span className="w-n">{i + 1}</span><span className="w-t"><b>{g}</b></span></li>)}</ol></>) });
  if (m.busiest && m.busiest.day) c.push({ key: 'day', label: 'Busiest day', body: (<><p className="w-kicker">Your busiest day</p><h2>{dateOnly(m.busiest.day)}</h2>{m.busiest.minutes != null && <p>{plural(m.busiest.minutes, 'minute')} of music</p>}</>) });
  if (m.first || m.last) c.push({ key: 'firstlast', label: 'First and last song', body: (<>
    {m.first && <><p className="w-kicker">First song of the year</p><h2 className="w-h-sm">{m.first.title}</h2><p>{m.first.artist}</p></>}
    {m.last && <><p className="w-kicker" style={{ marginTop: 16 }}>Last song so far</p><h2 className="w-h-sm">{m.last.title}</h2><p>{m.last.artist}</p></>}
  </>) });
  if (m.streak != null) c.push({ key: 'streak', label: 'Longest streak', body: (<><p className="w-kicker">Longest listening streak</p><div className="big">{m.streak}</div><h2>{m.streak === 1 ? 'day' : 'days'} in a row</h2></>) });
  c.push({ key: 'outro', label: 'Thanks', body: (<><h2>That is a wrap</h2><p>Thanks for listening with Gaia Songs. Here is to more music in {Number(year) + 1}.</p></>) });
  return c;
}

function Story({ model, year }) {
  const cards = useMemo(() => cardsFor(model, year), [model, year]);
  const [idx, setIdx] = useState(0);
  const refs = useRef([]);
  const box = useRef(null);

  useEffect(() => {
    const root = box.current;
    if (!root || typeof IntersectionObserver === 'undefined') return undefined;
    const io = new IntersectionObserver((es) => {
      es.forEach((e) => { if (e.isIntersecting && e.intersectionRatio > 0.6) setIdx(Number(e.target.dataset.i)); });
    }, { root, threshold: [0.6] });
    refs.current.forEach((el) => el && io.observe(el));
    return () => io.disconnect();
  }, [cards]);

  const go = useCallback((i) => {
    const n = Math.max(0, Math.min(cards.length - 1, i));
    const el = refs.current[n];
    if (el) {
      const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      el.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' });
      el.focus({ preventScroll: true });
    }
    setIdx(n);
  }, [cards.length]);

  const onKey = (e) => {
    if (e.key === 'ArrowDown' || e.key === 'PageDown') { e.preventDefault(); go(idx + 1); }
    else if (e.key === 'ArrowUp' || e.key === 'PageUp') { e.preventDefault(); go(idx - 1); }
    else if (e.key === 'Home') { e.preventDefault(); go(0); }
    else if (e.key === 'End') { e.preventDefault(); go(cards.length - 1); }
  };

  return (
    <>
      <div className="wrapped wrapped-scroll" ref={box} onKeyDown={onKey} role="region" aria-label="Gaia Wrapped story, use arrow keys or the buttons to move between cards">
        {cards.map((c, i) => (
          <section key={c.key} data-i={i} ref={(el) => { refs.current[i] = el; }} tabIndex={0}
            className={`w-card w-anim ${i === idx ? 'active' : ''}`} style={{ background: GRAD[i % GRAD.length] }}
            aria-roledescription="slide" aria-label={`${i + 1} of ${cards.length}: ${c.label}`} data-testid="wrapped-card">
            <div className="w-inner">{c.body}</div>
            <span className="w-count" aria-hidden="true">{i + 1} / {cards.length}</span>
          </section>
        ))}
      </div>
      <div className="w-nav row" style={{ justifyContent: 'center' }}>
        <button className="btn" onClick={() => go(idx - 1)} disabled={idx === 0} data-testid="wrapped-prev"><Icon name="chevup" /> Prev</button>
        <span className="muted" aria-live="polite">Card {idx + 1} of {cards.length}</span>
        <button className="btn btn-primary" onClick={() => go(idx + 1)} disabled={idx === cards.length - 1} data-testid="wrapped-next">Next <Icon name="chevdown" /></button>
      </div>
    </>
  );
}

export default function Wrapped() {
  useDocTitle('Gaia Wrapped');
  const now = new Date().getFullYear();
  const [year, setYear] = useState(now);
  const years = Array.from({ length: 6 }, (_, i) => now - i);
  const state = useApi(`/api/wrapped${qs({ year })}`);
  return (
    <div className="page wrapped-page">
      <div className="row wrap">
        <h1 className="h-page">Gaia Wrapped</h1>
        <span className="spacer" />
        <label className="row" style={{ gap: 8 }}>
          <span className="muted">Year</span>
          <select className="select" value={year} onChange={(e) => setYear(Number(e.target.value))} data-testid="wrapped-year">
            {years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </label>
      </div>
      <Async state={state} skeleton={<div role="status" aria-label="Loading your wrapped"><Skeleton h={420} r={20} style={{ maxWidth: 440, margin: '0 auto' }} /></div>}>
        {(d) => {
          const m = buildModel(d || {});
          const enough = m.tracks.length > 0 || (m.minutes || 0) > 0;
          if (!enough) return <Empty icon="sparkle" title="Not enough listening yet">Keep listening and come back later. Your {year} Wrapped will appear here.</Empty>;
          return <Story model={m} year={year} />;
        }}
      </Async>
    </div>
  );
}
