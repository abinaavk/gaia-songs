import React from 'react';
import EntityList from './EntityList';
import { nameOf } from './common';

const cfg = {
  title: 'Albums', noun: 'Album', base: '/api/admin/albums', listKey: 'albums', icon: 'album', primary: 'title',
  fields: [{ key: 'title', label: 'Title', required: true }, { key: 'album_artist', label: 'Album artist' }, { key: 'year', label: 'Year', type: 'number' }],
  cols: [['artist', 'Artist', (r) => nameOf(r.album_artist) || nameOf(r.artist)], ['year', 'Year', (r) => r.year || ''], ['track_count', 'Tracks', (r) => r.track_count ?? r.tracks ?? '']],
};
export default function Albums() { return <EntityList cfg={cfg} />; }
