import React from 'react';
import { uiStore } from '../lib/stores';
import { useStore } from '../lib/store';

export default function Toasts() {
  const toasts = useStore(uiStore, (s) => s.toasts);
  const ann = useStore(uiStore, (s) => s.announce);
  return (
    <>
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.message}</div>)}
      </div>
      <div className="sr-only" aria-live="polite" aria-atomic="true" data-testid="live-region">{ann}</div>
    </>
  );
}
