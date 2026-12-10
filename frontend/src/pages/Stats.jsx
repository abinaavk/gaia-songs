import React, { useState, useMemo } from 'react';
import { useApi, useDocTitle } from '../lib/hooks';
import { qs } from '../lib/api';
import { durLong, plural } from '../lib/fmt';
import Tabs from '../components/Tabs';
import Cover from '../components/Cover';
import { Async, Skeleton, Empty } from '../components/States';
import TrackTable from '../components/TrackTable';
import './pages.css';

const RANGES = [['week', 'Week'], ['month', 'Month'], ['year', 'Year'], ['all', 'All time']];
const arr = (x) => (Array.isArray(x) ? x : x && Array.isArray(x.items) ? x.items : []);

export function normTracks(list) {
  return arr(list).map((it) => (it && it.track ? { ...it.track, play_count: it.plays ?? it.track.play_count } : it)).filter(Boolean);
}
export function normArtists(list) {
  return arr(list).map((a) => {
    const base = a.artist || a;
    return {
      id: base.id, name: base.name || base.artist || 'Unknown',
      image: base.image_id ?? base.cover_id ?? a.image_id ?? a.cover_id ?? null,
      plays: a.plays ?? a.play_count ?? null, ms: a.ms ?? a.ms_played ?? null,
    };
  });
}
function normGenres(list) {
  const out = arr(list).map((g) => (typeof g === 'string'
    ? { name: g, v: 0 }
    : { name: g.genre || g.name || 'Unknown', v: Number(g.ms ?? g.plays ?? g.count ?? g.value ?? 0) }));
  const hasV = out.some((g) => g.v > 0);
  return hasV ? out : out.map((g, i) => ({ ...g, v: out.length - i }));
}

function dayLabel(d, opts) {
  const dt = new Date(`${String(d).slice(0, 10)}T12:00:00`);
  return isNaN(dt) ? String(d) : dt.toLocaleDateString(undefined, opts);
}
const mins = (ms) => Math.round((ms || 0) / 60000);

function DayChart({ days }) {
  const W = 640, H = 220, L = 36, B = 28, T = 10;
  const max = Math.max(1, ...days.map((d) => d.ms || 0));
  const n = days.length;
  const bw = (W - L) / Math.max(n, 1);
  const labelEvery = Math.ceil(n / 8);
  const maxMin = mins(max);
  const label = `Minutes listened per day. ${n} days, peak ${maxMin} minutes.`;
  return (
    <figure className="chart-fig">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} className="chart-svg" data-testid="stats-bars">
        {[0, 0.5, 1].map((f) => {
          const y = T + (H - B - T) * (1 - f);
          return (
            <g key={f}>
              <line x1={L} x2={W} y1={y} y2={y} stroke="var(--line)" />
              <text x={L - 6} y={y + 4} textAnchor="end" fontSize="11" fill="var(--muted)">{Math.round(maxMin * f)}</text>
            </g>
          );
        })}
        {days.map((d, i) => {
          const h = ((d.ms || 0) / max) * (H - B - T);
          const x = L + i * bw;
          return (
            <g key={d.day + i}>
              <rect x={x + bw * 0.15} y={H - B - h} width={Math.max(bw * 0.7, 1)} height={Math.max(h, d.ms ? 1 : 0)} rx={Math.min(3, bw * 0.3)} fill="var(--accent)">
                <title>{`${dayLabel(d.day)}: ${mins(d.ms)} min`}</title>
              </rect>
              {i % labelEvery === 0 && (
                <text x={x + bw / 2} y={H - 8} textAnchor="middle" fontSize="11" fill="var(--muted)">{dayLabel(d.day, { month: 'short', day: 'numeric' })}</text>
              )}
            </g>
          );
        })}
      </svg>
      <table className="sr-only">
        <caption>Minutes listened per day</caption>
        <thead><tr><th>Day</th><th>Minutes</th></tr></thead>
        <tbody>{days.map((d, i) => <tr key={i}><td>{dayLabel(d.day)}</td><td>{mins(d.ms)}</td></tr>)}</tbody>
      </table>
    </figure>
  );
}

const PALETTE = ['var(--accent)', '#38bdf8', '#a78bfa', '#fb7185', '#fbbf24', '#a3e635', '#f472b6', '#94a3b8'];

function Donut({ genres }) {
  const top = genres.slice(0, 6);
  const total = genres.reduce((s, g) => s + g.v, 0) || 1;
  const R = 70, C = 2 * Math.PI * R;
  let acc = 0;
  const label = `Top genres: ${top.map((g) => `${g.name} ${Math.round((g.v / total) * 100)}%`).join(', ')}`;
  return (
    <figure className="chart-fig donut-wrap">
      <svg viewBox="0 0 200 200" role="img" aria-label={label} className="donut-svg" data-testid="stats-genres">
        <g transform="rotate(-90 100 100)">
          {top.map((g, i) => {
            const len = (g.v / total) * C;
            const el = <circle key={g.name} cx="100" cy="100" r={R} fill="none" stroke={PALETTE[i]} strokeWidth="28" strokeDasharray={`${Math.max(len - 1, 0)} ${C}`} strokeDashoffset={-acc}><title>{`${g.name}: ${Math.round((g.v / total) * 100)}%`}</title></circle>;
            acc += len;
            return el;
          })}
        </g>
        <text x="100" y="105" textAnchor="middle" fontSize="14" fontWeight="700" fill="var(--text)">{plural(genres.length, 'genre')}</text>
      </svg>
      <ul className="legend">
        {top.map((g, i) => (
          <li key={g.name}><span className="dot" style={{ background: PALETTE[i] }} /><span className="ell">{g.name}</span><span className="muted">{Math.round((g.v / total) * 100)}%</span></li>
        ))}
      </ul>
      <table className="sr-only">
        <caption>Top genres</caption>
        <thead><tr><th>Genre</th><th>Share</th></tr></thead>
        <tbody>{top.map((g) => <tr key={g.name}><td>{g.name}</td><td>{Math.round((g.v / total) * 100)}%</td></tr>)}</tbody>
      </table>
    </figure>
  );
}

function StatsBody({ data, range }) {
  const days = useMemo(() => arr(data.by_day), [data]);
  const genres = useMemo(() => normGenres(data.top_genres), [data]);
  const tracks = useMemo(() => normTracks(data.top_tracks), [data]);
  const artists = useMemo(() => normArtists(data.top_artists), [data]);
  const total = data.total_ms || 0;
  if (!total && !tracks.length && !days.length) {
    return <Empty icon="chart" title="Nothing to show yet">Play some music and your listening stats will appear here.</Empty>;
  }
  return (
    <>
      <div className="card stat-card">
        <div className="muted">Total listening time</div>
        <div className="stat-big" data-testid="stats-total">{durLong(total)}</div>
      </div>
      <div className="charts" style={{ marginTop: 16 }}>
        {days.length > 0 && (
          <section className="card" aria-labelledby="st-days">
            <h2 className="h-sec" id="st-days" style={{ marginTop: 0 }}>Minutes per day</h2>
            <DayChart days={days} />
          </section>
        )}
        {genres.length > 0 && (
          <section className="card" aria-labelledby="st-genres">
            <h2 className="h-sec" id="st-genres" style={{ marginTop: 0 }}>Top genres</h2>
            <Donut genres={genres} />
          </section>
        )}
      </div>
      {artists.length > 0 && (
        <section aria-labelledby="st-artists">
          <h2 className="h-sec" id="st-artists">Top artists</h2>
          <ol className="artist-list" data-testid="stats-artists">
            {artists.slice(0, 10).map((a, i) => (
              <li key={`${a.id}-${i}`}>
                <a className="artist-item" href={a.id ? `/artist/${a.id}` : undefined}>
                  <Cover id={a.image} round size={300} label={a.name} />
                  <span className="ell artist-name"><span className="muted">{i + 1}. </span>{a.name}</span>
                  <span className="muted small">{a.plays != null ? plural(a.plays, 'play') : a.ms != null ? durLong(a.ms) : ''}</span>
                </a>
              </li>
            ))}
          </ol>
        </section>
      )}
      {tracks.length > 0 && (
        <section aria-labelledby="st-tracks">
          <h2 className="h-sec" id="st-tracks">Top tracks</h2>
          <TrackTable tracks={tracks} context={{ type: 'stats', id: range, title: 'Your top tracks' }} columns={['num', 'title', 'album', 'duration']} />
        </section>
      )}
    </>
  );
}

export default function Stats() {
  useDocTitle('Your stats');
  const [range, setRange] = useState('month');
  const state = useApi(`/api/stats${qs({ range })}`);
  return (
    <div className="page stats-page">
      <h1 className="h-page">Your listening stats</h1>
      <Tabs tabs={RANGES} value={range} onChange={setRange} label="Time range" />
      <Async state={state} skeleton={<div role="status" aria-label="Loading stats"><Skeleton h={90} r={8} /><Skeleton h={220} r={8} style={{ marginTop: 16 }} /></div>}>
        {(data) => <StatsBody data={data} range={range} />}
      </Async>
    </div>
  );
}
