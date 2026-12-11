import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useApi, useDocTitle } from '../lib/hooks';
import { Async, SkeletonShelf, Empty } from '../components/States';
import { Shelf } from '../components/Cards';
import Cover from '../components/Cover';
import { playContext } from '../player/sync';
import { useStore } from '../lib/store';
import { authStore } from '../lib/stores';

const KINDS = [['all', 'All'], ['tracks', 'Songs'], ['albums', 'Albums'], ['mixes', 'Mixes'], ['playlists', 'Playlists'], ['artists', 'Artists']];

export default function Home() {
  useDocTitle('Home');
  const state = useApi('/api/home');
  const user = useStore(authStore, (s) => s.user);
  const [kind, setKind] = useState('all');
  return (
    <div className="page">
      <Async state={state} skeleton={<><SkeletonShelf /><SkeletonShelf /></>}>
        {(d) => {
          const all = d.shelves || [];
          const kinds = KINDS.filter(([k]) => k === 'all' || all.some((x) => x.kind === k));
          const shelves = kind === 'all' ? all : all.filter((x) => x.kind === kind);
          const quick = (shelves.find((s) => s.id === 'jump_back_in')?.items || []).slice(0, 6);
          return (
            <>
              <h1 className="h-page" data-testid="greeting">{d.greeting || 'Welcome'}</h1>
              {kinds.length > 2 && (
                <div className="home-chips" role="group" aria-label="Show on home" data-testid="home-filter">
                  {kinds.map(([k, label]) => <button key={k} className={`chip ${kind === k ? 'on' : ''}`} aria-pressed={kind === k} onClick={() => setKind(k)}>{label}</button>)}
                </div>
              )}
              {kind === 'all' && quick.length > 0 && (
                <div className="quick">
                  {quick.map((a) => (
                    <Link key={a.id} to={`/album/${a.id}`} onClick={() => { /* navigate only */ }}>
                      <Cover id={a.cover_id} color={a.color} size={96} /><span className="ell">{a.title}</span>
                    </Link>
                  ))}
                </div>
              )}
              {all.length === 0 && (
                <Empty icon="album" title="Your library is empty">
                  {user && user.role === 'admin' ? <>Upload some music in <Link to="/admin/upload">Admin</Link> to get started.</> : <>No music has been published yet. You can <Link to="/contribute">contribute a track</Link>.</>}
                </Empty>
              )}
              {shelves.map((s) => <Shelf key={s.id} id={s.id} title={s.title} kind={s.kind} items={s.items} scroll />)}
            </>
          );
        }}
      </Async>
    </div>
  );
}
void playContext;
