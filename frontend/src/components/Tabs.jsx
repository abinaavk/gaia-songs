import React from 'react';
// <Tabs tabs={[['id','Label'],...]} value onChange />
export default function Tabs({ tabs, value, onChange, label = 'Sections' }) {
  const onKey = (e) => {
    const i = tabs.findIndex((t) => t[0] === value);
    if (e.key === 'ArrowRight') onChange(tabs[(i + 1) % tabs.length][0]);
    if (e.key === 'ArrowLeft') onChange(tabs[(i - 1 + tabs.length) % tabs.length][0]);
  };
  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
      {tabs.map(([id, text]) => (
        <button key={id} role="tab" aria-selected={value === id} tabIndex={value === id ? 0 : -1} className={`tab ${value === id ? 'on' : ''}`} onClick={() => onChange(id)}>{text}</button>
      ))}
    </div>
  );
}
