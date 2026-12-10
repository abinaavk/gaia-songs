import React, { useState } from 'react';
import { coverUrl } from '../lib/api';
import { hashColor } from '../lib/fmt';
import Icon from './Icon';

// <Cover id={cover_id} color={color} size={300} round alt="" />  -> square with placeholder fallback
export default function Cover({ id, color, size = 300, round = false, className = '', alt = '', icon = 'album', label }) {
  const [bad, setBad] = useState(false);
  const bg = color || hashColor(String(id || label || ''));
  return (
    <div className={`cover ${round ? 'round' : ''} ${className}`} style={{ background: bg }}>
      {id && !bad ? (
        <img src={coverUrl(id, size)} alt={alt} loading="lazy" decoding="async" onError={() => setBad(true)} draggable="false" />
      ) : (
        <Icon name={round ? 'user' : icon} size="40%" className="cover-ph" />
      )}
    </div>
  );
}
