import React from 'react';
import EntityList from './EntityList';

const cfg = {
  title: 'Artists', noun: 'Artist', base: '/api/admin/artists', listKey: 'artists', icon: 'mic', primary: 'name', round: true, merge: true,
  imageEndpoint: (id) => `/api/admin/artists/${id}/image`,
  fields: [{ key: 'name', label: 'Name', required: true }, { key: 'bio', label: 'Bio', type: 'textarea' }],
  cols: [['track_count', 'Tracks', (r) => r.track_count ?? r.tracks ?? ''], ['album_count', 'Albums', (r) => r.album_count ?? r.albums ?? '']],
};
export default function Artists() { return <EntityList cfg={cfg} />; }
