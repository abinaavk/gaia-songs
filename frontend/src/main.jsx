import React from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { applyTheme, settingsStore } from './lib/stores';
import './styles.css';

applyTheme();
settingsStore.subscribe(applyTheme);
window.matchMedia('(prefers-color-scheme: light)').addEventListener?.('change', () => applyTheme());

createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
);

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => { navigator.serviceWorker.register('/sw.js').catch(() => {}); });
}
